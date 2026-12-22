"""atlas_survey.py — セットアップ時に、ビルドの仕組みと構成の候補を調べる（#12・docs/designs/configuration-views.md）。

解析対象の断面を**読むだけ**で（ビルドも設定の実行もしない。SB-5）、次の 2 つを作る:

- 構成の候補（人が採否を決めるもの）: CMake のプリセット・defconfig・CI の行列・tsconfig など
- 切り替え（候補の値を決める材料。採否は決めない）: option()・--enable-*・Make の条件・よく出る条件マクロなど

どちらにも、見つけた所の ``path:line`` を付ける。正規表現と行の字下げで読むので、マクロや変数で組み立てた
構成は見つからない。見つからない分は、人が回答の ``add`` で足す。

人の回答（JSON）を候補と突き合わせて、採る・外す・足すに分けるのもここで行う（``decide``）。
ファイルを書くのは atlas_run.py。Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path

import atlas_unit

MAX_BYTES = 2_000_000  # これより大きいファイルは読まない（生成物・データ）
TOP_MACROS = 30
MAX_LINE = 2000  # 1 行が長すぎるもの（生成物・細工した入力）は、ここで切る。JSON は切らない
MAX_FLOW_LINES = 500  # 行をまたぐ [ … ] を追う上限
# 解析対象のファイルの形が想定と違うときに起きうる例外。調査は止めず、注意に書く
BROKEN = (ValueError, AttributeError, TypeError, KeyError, RecursionError)
LIST_MAX = 60  # 人が読む一覧に並べる切り替えの上限（JSON には全部残す）
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
# 同梱された他のプロジェクトと生成物の置き場。候補にせず、除いたことを報告に書く
BUNDLED_DIRS = {
    "third_party",
    "third-party",
    "3rdparty",
    "thirdparty",
    "vendor",
    "external",
    "extern",
    "deps",
    "node_modules",
    "bower_components",
    "dist",
    ".git",
}
C_EXT = (".c", ".cc", ".cpp", ".cxx", ".m", ".mm")
H_EXT = (".h", ".hh", ".hpp", ".hxx", ".inl", ".inc", ".ipp")
TS_EXT = (".ts", ".tsx", ".mts", ".cts")
BUILD_TYPES = ("Debug", "Release")


class SurveyError(Exception):
    """入力の誤り（1 行で知らせる）。"""


# ---- 断面を読む -------------------------------------------------------------------------------


class Tree:
    """断面のファイルの一覧と中身。同梱物と SOURCE_EXCLUDE を除く。"""

    def __init__(self, root: Path, excluded: Callable[[str], bool] = lambda _p: False) -> None:
        self.root = root
        self.files: list[str] = []
        self.bundled: Counter[str] = Counter()
        self.unread: list[str] = []
        self._text: dict[str, list[str]] = {}
        for base, dirs, names in os.walk(root):
            dirs.sort()
            for name in sorted(names):
                full = Path(base) / name
                rel = full.relative_to(root).as_posix()
                if full.is_symlink() or not full.is_file():
                    continue
                parts = rel.split("/")[:-1]
                hit = next((i for i, p in enumerate(parts) if p.lower() in BUNDLED_DIRS), None)
                if hit is not None:
                    self.bundled["/".join(parts[: hit + 1])] += 1
                elif not excluded(rel):
                    self.files.append(rel)
        self.files.sort()

    def lines(self, rel: str) -> list[str]:
        if rel not in self._text:
            path = self.root / rel
            try:
                big = path.stat().st_size > MAX_BYTES
                text = "" if big else path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                big, text = True, ""
            if big:
                self.unread.append(rel)
            # git と同じく \n だけで分ける（splitlines は改ページなどでも分けるので、行の番号がずれる）
            lines = [x.rstrip("\r") for x in text.split("\n")]
            if lines and not lines[-1]:
                lines.pop()
            if not rel.lower().endswith(".json"):
                lines = [x[:MAX_LINE] for x in lines]
            if rel.lower().endswith(C_EXT + H_EXT):
                return lines  # ソースは 1 回しか読まないので持ち続けない
            self._text[rel] = lines
        return self._text[rel]

    def named(self, *globs: str) -> list[str]:
        return [f for f in self.files if any(fnmatch.fnmatchcase(posixpath.basename(f), g) for g in globs)]

    def count(self, exts: tuple[str, ...], base: str = "") -> int:
        prefix = f"{base}/" if base else ""
        return sum(1 for f in self.files if f.startswith(prefix) and f.lower().endswith(exts))


def tops(paths: Iterable[str]) -> list[str]:
    """上の階層に同じ種類のファイルが無いもの（ビルドの根）だけを残す。"""
    dirs = {posixpath.dirname(p) for p in paths}

    def nested(d: str) -> bool:
        while d:
            d = posixpath.dirname(d)
            if d in dirs:
                return True
        return False

    return [p for p in paths if not nested(posixpath.dirname(p))]


def find_line(lines: list[str], pattern: str, start: int = 0) -> int:
    """pattern に合う最初の行の番号（1 始まり）。無ければ 1。"""
    rx = re.compile(pattern)
    return next((i for i, line in enumerate(lines[start:], start + 1) if rx.search(line)), 1)


class Found:
    """調査の結果を集める。"""

    def __init__(self, tree: Tree) -> None:
        self.tree = tree
        self.systems: list[dict] = []
        self.candidates: list[dict] = []
        self.switches: list[dict] = []
        self.notes: list[str] = []

    def system(self, name: str, rel: str, line: int, note: str = "") -> None:
        self.systems.append({"system": name, "evidence": f"{rel}:{line}", "note": note})

    def candidate(
        self,
        cid: str,
        build: str,
        options: list[str],
        rel: str,
        line: int,
        *,
        sources: int | None = None,
        recommend: bool = False,
        why: str = "",
        note: str = "",
    ) -> None:
        known = {c["id"] for c in self.candidates}
        base, n = cid, 1
        while cid in known:  # 同じ名前の候補が 2 か所にあるとき
            n += 1
            cid = f"{base}~{n}"
        self.candidates.append(
            {
                "id": cid,
                "build": build,
                "options": options,
                "evidence": f"{rel}:{line}",
                "sources": sources,
                "recommended": recommend,
                "why": why,
                "note": note,
            }
        )

    def switch(self, kind: str, name: str, value: str, rel: str, line: int) -> None:
        self.switches.append({"kind": kind, "name": name, "value": value, "evidence": f"{rel}:{line}"})


# ---- CMake -----------------------------------------------------------------------------------


def json_name(name: str) -> str:
    """JSON に書かれた文字列に合う正規表現（そのままの字と \\uXXXX のどちらでも）。"""
    forms = {json.dumps(name, ensure_ascii=False), json.dumps(name)}
    return "(?i:" + "|".join(re.escape(f) for f in sorted(forms)) + ")"


def cmake_presets(found: Found, rel: str) -> tuple[list[dict], set[str]]:
    """rel と、そこから include したファイルの configurePresets（どのファイルにあるかと行つき）と、読んだファイル。"""
    out: list[dict] = []
    todo, seen = [rel], set()
    while todo:
        cur = todo.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        lines = found.tree.lines(cur)
        try:
            data = json.loads("\n".join(lines))
            presets = [p for p in data.get("configurePresets", []) if isinstance(p, dict) and p.get("name")]
            includes = [i for i in data.get("include", []) if isinstance(i, str)]
        except BROKEN as e:
            found.notes.append(f"{cur} を JSON として読めません（{e}）。プリセットは人が確かめてください")
            continue
        start = find_line(lines, r'"configurePresets"') - 1
        for p in presets:
            name = str(p["name"])
            line = find_line(lines, r'"name"\s*:\s*' + json_name(name), start)
            out.append({**p, "name": name, "_file": cur, "_line": line})
        for inc in includes:
            target = posixpath.normpath(posixpath.join(posixpath.dirname(cur), inc))
            if target in found.tree.files:
                todo.append(target)
            else:
                found.notes.append(f"{cur} の include {inc} は断面に無いか、変数を含むため読んでいません")
    return out, seen


def preset_resolved(presets: dict[str, dict], name: str, memo: dict[str, dict] | None = None) -> dict:
    """継承をたどった cacheVariables（cache）と condition。先に書いた親が後の親より優先し、自分の値が最も優先する。"""
    memo = {} if memo is None else memo
    if name in memo:
        return memo[name]
    memo[name] = {"cache": {}, "condition": None}  # 循環した継承はここで止まる
    preset = presets.get(name)
    if preset is None:
        return memo[name]
    parents = preset.get("inherits") or []
    parents = [parents] if isinstance(parents, str) else parents
    cache: dict[str, str] = {}
    condition = None
    for parent in reversed(parents if isinstance(parents, list) else []):
        above = preset_resolved(presets, str(parent), memo)
        cache.update(above["cache"])
        condition = above["condition"] or condition
    own = preset.get("cacheVariables")
    for key, value in own.items() if isinstance(own, dict) else ():
        if isinstance(value, dict):
            value = value.get("value")
        if value is None:
            cache.pop(key, None)
        else:
            cache[key] = ("ON" if value else "OFF") if isinstance(value, bool) else str(value)
    if "condition" in preset:  # null は、親の condition を打ち消す
        condition = preset["condition"]
    memo[name] = {"cache": cache, "condition": condition}
    return memo[name]


def strip_hash(line: str) -> str:
    return re.sub(r"(^|\s)#.*", "", line)


def cmake_code(lines: list[str]) -> list[str]:
    """# のコメントと #[[ … ]] のコメントを空にした行。"""
    out, closing = [], ""
    for raw in lines:
        line = raw
        if closing:
            if closing not in line:
                out.append("")
                continue
            line = line.split(closing, 1)[1]
            closing = ""
        m = re.search(r"#\[(=*)\[", line)
        if m:
            end = f"]{m.group(1)}]"
            rest = line[m.end() :]
            if end in rest:
                line = line[: m.start()] + rest.split(end, 1)[1]
            else:
                closing, line = end, line[: m.start()]
        out.append(strip_hash(line))
    return out


def survey_cmake(found: Found) -> None:
    tree = found.tree
    lists = tree.named("CMakeLists.txt")
    roots = tops(lists)
    with_presets = set()
    files = {rel: cmake_presets(found, rel) for rel in tree.named("CMakePresets.json")}
    included = {f for rel, (_, seen) in files.items() for f in seen - {rel}}
    for rel, (found_presets, _) in files.items():
        if rel in included:  # ほかのプリセットの一部で、ここがビルドの根ではない
            continue
        table = {p["name"]: p for p in found_presets}
        memo: dict[str, dict] = {}
        shown = [p for p in found_presets if not p.get("hidden")]
        base = posixpath.dirname(rel)
        if shown:
            with_presets.add(base)
        for p in shown:
            try:
                resolved = preset_resolved(table, p["name"], memo)
            except BROKEN as e:
                found.notes.append(f"{p['_file']} のプリセット {p['name']} の継承を読めません（{type(e).__name__}）")
                resolved = {"cache": {}, "condition": True}
            note = " ".join(f"{k}={v}" for k, v in sorted(resolved["cache"].items()))
            if resolved["condition"]:
                note += "（condition あり: 使える環境が限られる）"
            found.candidate(
                f"cmake-preset:{base + ':' if base else ''}{p['name']}",
                "cmake",
                ["--preset", p["name"]],
                p["_file"],
                p["_line"],
                sources=tree.count(C_EXT, base),
                recommend=not resolved["condition"],
                why="プロジェクトが名前を付けて管理している構成" if not resolved["condition"] else "",
                note=note.strip(),
            )
    for rel in roots:
        lines = tree.lines(rel)
        base = posixpath.dirname(rel)
        found.system("CMake", rel, find_line(cmake_code(lines), r"(?i)^\s*project\s*\("))
        if base in with_presets:
            continue
        stripped = cmake_code(lines)
        at = find_line(stripped, r"CMAKE_BUILD_TYPE|(?i:^\s*project\s*\()")
        text = "\n".join(stripped)
        m = re.search(r"(?i)set\s*\(\s*CMAKE_CONFIGURATION_TYPES\s+([^)]*)\)", text)
        words = re.split(r"\b(?:CACHE|PARENT_SCOPE)\b", m.group(1))[0] if m else ""
        named = re.findall(r"[A-Za-z]\w*", re.sub(r"\$\{[^}]*\}?", " ", words))
        for kind in dict.fromkeys([*BUILD_TYPES, *named]):
            found.candidate(
                f"cmake:{base or '.'}:{kind}",
                "cmake",
                [f"-DCMAKE_BUILD_TYPE={kind}"],
                rel,
                at,
                sources=tree.count(C_EXT, base),
                recommend=kind in BUILD_TYPES,
                why="プリセットが無いときの標準の種類（assert の有無が変わる）" if kind in BUILD_TYPES else "",
            )
    for rel in [*lists, *tree.named("*.cmake")]:
        for n, raw in enumerate(cmake_code(tree.lines(rel)), 1):
            line = re.sub(r"\s+", " ", raw)
            m = re.match(r"(?i)\s*(?:cmake_dependent_)?option\s*\(\s*([A-Za-z_]\w*)(.*)", line)
            if m:
                value = re.search(r"\b(ON|OFF|TRUE|FALSE|YES|NO|[01])\b[^\"]*$", m.group(2), re.I)
                found.switch("cmake-option", m.group(1), value.group(1) if value else "", rel, n)
                continue
            m = re.match(r"(?i)\s*set\s*\(\s*([A-Za-z_]\w*)\s+(.*?)\s+CACHE\s+(?:BOOL|STRING)\b", line)
            if m:
                found.switch("cmake-cache", m.group(1), m.group(2).strip('"'), rel, n)


# ---- Kconfig・Make・configure -------------------------------------------------------------------


def survey_kconfig(found: Found) -> None:
    tree = found.tree
    roots = tops(tree.named("Kconfig"))
    for rel in roots:
        found.system("Kconfig", rel, find_line(tree.lines(rel), r"^\s*(mainmenu|config|menu|source)\b"))
    configs = tree.named("*_defconfig", "defconfig", ".config")
    few = len(configs) <= 5
    for rel in configs:
        lines = tree.lines(rel)
        size = sum(1 for x in lines if re.match(r"CONFIG_\w+=", x))
        name = posixpath.basename(rel)
        found.candidate(
            f"defconfig:{rel}",
            "kconfig",
            [name] if name.endswith("defconfig") else [f"KCONFIG_CONFIG={rel}"],
            rel,
            find_line(lines, r"^CONFIG_"),
            recommend=few and name.endswith("defconfig"),
            why="数が少ないので、すべて対象にできる" if few and name.endswith("defconfig") else "",
            note=f"値を決めている項目 {size} 件",
        )


def survey_make(found: Found) -> None:
    tree = found.tree
    makefiles = tree.named("Makefile", "makefile", "GNUmakefile", "*.mk", "Makefile.am", "Makefile.in")
    acs = tree.named("configure.ac", "configure.in")
    ac_dirs = {posixpath.dirname(p) for p in tops(acs)}
    kconfig = {posixpath.dirname(p) for p in tree.named("Kconfig")}
    cmake = {posixpath.dirname(p) for p in tree.named("CMakeLists.txt")}
    for rel in tops(acs):
        lines = tree.lines(rel)
        base = posixpath.dirname(rel)
        line = find_line(lines, r"^\s*AC_INIT")
        found.system("Autotools", rel, line)
        found.candidate(
            f"configure:{base or '.'}",
            "autotools",
            [],
            rel,
            line,
            sources=tree.count(C_EXT, base),
            recommend=True,
            why="オプションなしの configure（配られるときの既定）",
        )
    for rel in acs:
        for n, raw in enumerate(tree.lines(rel), 1):
            line = re.sub(r"(^|\s)(dnl\b|#).*", "", raw)
            for kind, name in re.findall(r"AC_ARG_(ENABLE|WITH)\(\s*\[?([\w.+-]+)", line):
                found.switch("configure", f"--{kind.lower()}-{name}", "", rel, n)
    plain = [p for p in makefiles if posixpath.basename(p) in ("Makefile", "makefile", "GNUmakefile")]
    for rel in tops(plain):
        base = posixpath.dirname(rel)
        found.system("Make", rel, 1, "ほかの仕組みと同じ場所" if base in kconfig | cmake | ac_dirs else "")
        if base not in kconfig | ac_dirs:  # この 2 つでは Makefile は defconfig・configure の先で使われる
            found.candidate(
                f"make:{base or '.'}",
                "make",
                [],
                rel,
                1,
                sources=tree.count(C_EXT, base),
                recommend=base not in cmake,
                why="変数を渡さない make（既定）" if base not in cmake else "",
                note="同じ場所に CMake もある。どちらが正本かを決める" if base in cmake else "",
            )
    for rel in makefiles:
        for n, line in enumerate(tree.lines(rel), 1):
            m = re.match(r"\s*(?:else\s+)?(ifn?eq|ifn?def)\b\s*(.*)", line)
            if not m:
                continue
            names = re.findall(r"\$[({]([A-Za-z_]\w*)[)}]", m.group(2))  # $(filter …) などの関数は名前でない
            if m.group(1).endswith("def"):
                names = re.findall(r"^[A-Za-z_]\w*", m.group(2))
            for name in dict.fromkeys(n for n in names if n != "MAKECMDGOALS"):
                found.switch("make-variable", name, m.group(0).strip(), rel, n)


# ---- その他のビルド ----------------------------------------------------------------------------


def survey_other(found: Found) -> None:
    tree = found.tree
    for rel in tops(tree.named("meson.build")):
        base = posixpath.dirname(rel)
        line = find_line(tree.lines(rel), r"^\s*project\s*\(")
        found.system("Meson", rel, line)
        found.candidate(
            f"meson:{base or '.'}", "meson", [], rel, line, recommend=True, why="オプションなしの meson setup（既定）"
        )
    for rel in tree.named("meson_options.txt", "meson.options"):
        for n, line in enumerate(tree.lines(rel), 1):
            m = re.match(r"\s*option\s*\(\s*'([^']+)'(.*)", line)
            if m:
                value = re.search(r"value\s*:\s*([^,)]+)", m.group(2))
                found.switch("meson-option", m.group(1), value.group(1).strip() if value else "", rel, n)
    for rel in tree.named(".gn"):
        found.system("GN", rel, 1)
        base = posixpath.dirname(rel)
        found.candidate(
            f"gn:{base or '.'}", "gn", [], rel, 1, recommend=True, why="args を渡さない gn gen（既定。is_debug=true）"
        )
    gn_files = tree.named("BUILD.gn", "*.gni", "args.gn", "*.gn")
    for rel in gn_files:
        lines = tree.lines(rel)
        name = posixpath.basename(rel)
        if name not in ("BUILD.gn", ".gn") and name.endswith(".gn"):
            found_args = [re.match(r"\s*(\w+)\s*=\s*(.+)", strip_hash(x)) for x in lines]
            pairs = [f"{m.group(1)}={m.group(2).strip()[:80]}" for m in found_args if m]
            if pairs:
                note = " ".join(pairs[:12]) + (" …" if len(pairs) > 12 else "")
                found.candidate(f"gn-args:{rel}", "gn", [f"--args=import('//{rel}')"], rel, 1, note=note)
            continue
        depth = 0
        for n, raw in enumerate(lines, 1):
            line = strip_hash(raw)
            if depth == 0:
                opened = re.match(r"\s*declare_args\s*\(\s*\)\s*\{(.*)", line)
                if not opened:
                    continue
                depth, line = 1, opened.group(1)
            m = re.match(r"\s*([a-z_]\w*)\s*=\s*(.*)", line)
            if m and depth == 1:
                found.switch("gn-arg", m.group(1), m.group(2).strip().removesuffix("}").strip(), rel, n)
            depth += line.count("{") - line.count("}")
    bazel = [p for p in tree.named("MODULE.bazel", "WORKSPACE", "WORKSPACE.bazel")]
    for rel in {posixpath.dirname(p): p for p in reversed(tops(bazel))}.values():
        found.system("Bazel", rel, 1)
        base = posixpath.dirname(rel)
        found.candidate(f"bazel:{base or '.'}", "bazel", [], rel, 1, recommend=True, why="--config なし（既定）")
    for rel in tree.named(".bazelrc", "*.bazelrc"):
        seen: set[str] = set()
        for n, line in enumerate(tree.lines(rel), 1):
            m = re.match(r"\s*(?:build|common)(?::([\w.-]+))\s+(.*)", line)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                found.candidate(
                    f"bazel-config:{m.group(1)}", "bazel", [f"--config={m.group(1)}"], rel, n, note=m.group(2)[:200]
                )
    for rel in tops(tree.named("SConstruct")):
        found.system("SCons", rel, 1)
        base = posixpath.dirname(rel)
        found.candidate(f"scons:{base or '.'}", "scons", [], rel, 1, recommend=True, why="変数を渡さない scons（既定）")
    for rel in tree.named("*.vcxproj"):
        for n, line in enumerate(tree.lines(rel), 1):
            m = re.search(r'<ProjectConfiguration\s+Include="([^"|]+)\|([^"]+)"', line)
            if m:
                options = [rel, f"/p:Configuration={m.group(1)}", f"/p:Platform={m.group(2)}"]
                found.candidate(f"msbuild:{rel}:{m.group(1)}-{m.group(2)}", "msbuild", options, rel, n)
    for rel in tops(tree.named("Cargo.toml")):
        found.system("Cargo", rel, 1)
        base = posixpath.dirname(rel)
        found.candidate(f"cargo:{base or '.'}", "cargo", [], rel, 1, recommend=True, why="既定の features")
    for rel in tree.named("Cargo.toml"):
        section = ""
        for n, line in enumerate(tree.lines(rel), 1):
            if m := re.match(r"\s*\[+([^\]]+)\]", line):
                section = m.group(1).strip()
            elif section == "features" and (m := re.match(r"\s*([\w-]+)\s*=\s*(.*)", line)):
                found.switch("cargo-feature", m.group(1), m.group(2).strip(), rel, n)
    scripts = [p for p in tree.named("build.sh", "build.bat", "build.cmd", "build.ps1", "build.py", "make.bat")]
    for rel in tops(scripts):
        found.system("独自のスクリプト", rel, 1, "中身は読み解いていない。渡す引数と構成を人が確かめる")


# ---- TypeScript ------------------------------------------------------------------------------


def survey_typescript(found: Found) -> None:
    tree = found.tree
    configs = tree.named("tsconfig.json", "tsconfig.*.json", "tsconfig-*.json")
    roots = set(tops(configs))
    for rel in configs:
        base, name = posixpath.split(rel)
        if rel in roots and name == "tsconfig.json":
            found.system("TypeScript", rel, 1)
        product = bool(re.search(r"app|build|prod|release", name)) and "spec" not in name
        siblings = [p for p in configs if posixpath.dirname(p) == base]
        alone = name == "tsconfig.json" and len(siblings) == 1 and rel in roots
        why = "製品のビルドに使う名前" if product else "この場所でただ 1 つの tsconfig" if alone else ""
        found.candidate(
            f"tsconfig:{rel}",
            "tsc",
            ["-p", rel],
            rel,
            1,
            sources=tree.count(TS_EXT, base),
            recommend=product or alone,
            why=why,
        )
    for rel in tree.named("angular.json"):
        lines = tree.lines(rel)
        try:
            projects = json.loads("\n".join(lines)).get("projects", {})
            found_configs = [
                (project, config)
                for project, body in projects.items()
                for config in (body.get("architect") or body.get("targets") or {})
                .get("build", {})
                .get("configurations", {})
            ]
        except BROKEN as e:
            found.notes.append(f"{rel} を JSON として読めません（{e}）")
            continue
        for project, config in found_configs:
            at = find_line(lines, re.escape(json.dumps(project)) + r"\s*:")
            line = find_line(lines, re.escape(json.dumps(config)) + r"\s*:", at - 1)
            found.candidate(
                f"angular:{project}:{config}",
                "angular",
                [project, f"--configuration={config}"],
                rel,
                line,
                recommend=config == "production",
                why="製品のビルド" if config == "production" else "",
            )
    for rel in tree.named("package.json"):
        lines = tree.lines(rel)
        try:
            scripts = json.loads("\n".join(lines)).get("scripts", {})
            rows = [(str(k), str(v)) for k, v in scripts.items()]
        except BROKEN:
            continue
        start = find_line(lines, r'"scripts"\s*:') - 1
        for key, value in rows:
            if re.search(r"build|bundle|compile", key):
                found.switch(
                    "npm-script", key, value, rel, find_line(lines, re.escape(json.dumps(key)) + r"\s*:", start)
                )
    for rel in tree.named("vite.config.*", "webpack*.config.*", "webpack.*.js", "rollup.config.*", "esbuild*.*"):
        for n, line in enumerate(tree.lines(rel), 1):
            if re.search(r"DefinePlugin|EnvironmentPlugin|\bdefine\s*:", line):
                found.switch("bundler-define", posixpath.basename(rel), line.strip()[:120], rel, n)


# ---- CI の行列 -------------------------------------------------------------------------------


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def yaml_code(line: str) -> str:
    return re.sub(r"(^|\s)#.*$", "", line).rstrip()


def yaml_lines(lines: list[str]) -> list[str]:
    """コメントと、`run: |` のようなブロックの文字列の中身を空にした行（番号は元のまま）。"""
    out, inside = [], -1
    for raw in lines:
        if inside >= 0 and (not raw.strip() or indent(raw) > inside):
            out.append("")
            continue
        text = yaml_code(raw)
        inside = indent(text) if re.search(r"(?::|-)\s+[|>][+-]?\d*[+-]?$", text) else -1
        out.append(text)
    return out


# YAML の、行列を読むのに要る部分だけ。節は dict（対応）・list（並び）・str（値）で、値には行の番号を付ける
Node = tuple[object, int]


def unquote(text: str) -> str:
    t = text.strip()
    return t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'" else t


def split_flow(body: str) -> list[str]:
    """a, "b, c", {d: e, f: g} を、いちばん外の , で分ける。"""
    out, depth, cur, quote = [], 0, [], ""
    for ch in body:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    return [x.strip() for x in [*out, "".join(cur)] if x.strip()]


KEY_RE = re.compile(r"(\"[^\"]*\"|'[^']*'|[^\s:\"'\[\]{}&*!|>%@`,-][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*)|$)")


def flow_node(text: str, line: int) -> Node:
    t = re.sub(r"^&\S+\s*", "", text.strip())
    if t.startswith("${{"):
        return t, line
    if t.startswith("[") and t.endswith("]"):
        return [flow_node(x, line) for x in split_flow(t[1:-1])], line
    if t.startswith("{") and t.endswith("}"):
        pairs = (re.match(r"(\"[^\"]*\"|'[^']*'|[^:]+?)\s*:\s*(.*)", x) for x in split_flow(t[1:-1]))
        return {unquote(m.group(1)): flow_node(m.group(2), line) for m in pairs if m}, line
    return unquote(t), line


class YamlBlock:
    """字下げで書いた YAML の一部を読む。読めない形は値の文字列のまま返す。"""

    def __init__(self, lines: list[str], at: int) -> None:
        self.rows = [(indent(x), x.strip(), n) for n, x in enumerate(lines[at:], at + 1) if x.strip()]
        self.i = 0

    def value(self, text: str, ind: int, line: int) -> Node:
        """key: や - の後ろの text と、必要なら続きの行。self.i は続きの行を指している。"""
        text = re.sub(r"^&\S+\s*", "", text.strip())
        if text[:1] in ("[", "{"):
            return self.flow(text, line)
        if text:
            return flow_node(text, line)
        if self.i < len(self.rows):
            nxt, body, n = self.rows[self.i]
            if nxt > ind or (nxt == ind and re.match(r"-(\s|$)", body)):
                if body[:1] in ("[", "{"):
                    self.i += 1
                    return self.flow(body, n)
                return self.block(nxt)
        return "", line

    def flow(self, text: str, line: int) -> Node:
        parts = [text]
        depth = sum(text.count(c) for c in "[{") - sum(text.count(c) for c in "]}")
        end = self.i + MAX_FLOW_LINES
        while depth > 0 and self.i < min(end, len(self.rows)):
            body = self.rows[self.i][1]
            depth += sum(body.count(c) for c in "[{") - sum(body.count(c) for c in "]}")
            parts.append(body)
            self.i += 1
        return flow_node(" ".join(parts), line)

    def block(self, ind: int) -> Node:
        first = self.rows[self.i][2]
        if re.match(r"-(\s|$)", self.rows[self.i][1]):
            items: list[Node] = []
            while self.i < len(self.rows):
                at, body, n = self.rows[self.i]
                if at != ind or not re.match(r"-(\s|$)", body):
                    break
                rest = body[1:].lstrip()
                inner = ind + len(body) - len(rest)
                if rest and KEY_RE.match(rest):  # - key: value は、key の位置から始まる対応
                    self.rows[self.i] = (inner, rest, n)
                    items.append(self.block(inner))
                else:
                    self.i += 1
                    items.append(self.value(rest, ind, n))
            return items, first
        out: dict[str, Node] = {}
        while self.i < len(self.rows):
            at, body, n = self.rows[self.i]
            m = KEY_RE.match(body)
            if at != ind or not m:
                if at > ind:  # 読めない続きの行は飛ばす
                    self.i += 1
                    continue
                break
            self.i += 1
            node, line = self.value(m.group(2) or "", ind, n)
            out[unquote(m.group(1))] = (node, line if isinstance(node, str) else n)
        return out, first


def show_node(node: object) -> str:
    if isinstance(node, dict):
        return " ".join(f"{k}={show_node(v[0])}" for k, v in node.items())
    if isinstance(node, list):
        return "[" + ", ".join(show_node(v[0]) for v in node) + "]"
    return str(node)


def matrix_entries(lines: list[str], at: int) -> tuple[list[tuple[str, str, int]], list[int]]:
    """matrix: の行（0 始まり）から (軸, 値, 行) と、読めなかった行。

    include の 1 件は軸を include に、名前つきの組（Azure）は軸を leg にして、値を k=v の並びにする。
    """
    block = YamlBlock(lines, at)
    ind, text, n = block.rows[0]
    m = re.match(r"(?:-\s+)?[\"']?matrix[\"']?\s*:\s*(.*)", text)
    block.i = 1
    root, _ = block.value(m.group(1) if m else "", ind, n)
    out: list[tuple[str, str, int]] = []
    unread: list[int] = []

    def axes(node: object, line: int) -> None:
        if not isinstance(node, dict) or not node:
            unread.append(line)
            return
        for key, (value, where) in node.items():
            if key in ("exclude", "alias"):
                continue
            if key == "parameters" and isinstance(value, dict):  # CircleCI
                axes(value, where)
            elif isinstance(value, dict):  # Azure Pipelines の名前つきの組
                out.append(("leg", f"{key}: {show_node(value)}", where))
            elif isinstance(value, list) and value:
                kind = "include" if key == "include" else key
                out.extend((kind, show_node(v), w) for v, w in value)
            elif isinstance(value, str) and value and not value.startswith("*"):
                if value.startswith(("[", "{")) or "${{" in value:  # 閉じていない・式で作る
                    unread.append(where)
                else:
                    out.append((key, value, where))
            else:
                unread.append(where)

    if isinstance(root, list):  # GitLab
        for node, line in root:
            axes(node, line)
    else:
        axes(root, n)
    return out, unread


def survey_ci(found: Found) -> None:
    tree = found.tree
    files = [
        f
        for f in tree.files
        if re.match(r"(.*/)?\.github/workflows/[^/]+\.ya?ml$", f)
        or re.search(r"(^|/)(\.gitlab-ci\.ya?ml|azure-pipelines\.ya?ml|\.circleci/config\.yml)$", f)
    ]
    for rel in files:
        lines = yaml_lines(tree.lines(rel))
        for at, line in enumerate(lines):
            if not re.match(r"\s*(?:-\s+)?[\"']?matrix[\"']?\s*:(\s|$)", line):
                if re.search(r"[{,\s][\"']?matrix[\"']?\s*:\s", line):
                    found.notes.append(f"{rel}:{at + 1} の行列は読めない形で書かれています。人が確かめてください")
                continue
            survey_matrix(found, rel, lines, at)
    for rel in tree.named("Jenkinsfile", "*.jenkinsfile"):
        axis, listing = "", False
        for n, line in enumerate(tree.lines(rel), 1):
            if m := re.search(r"\bname\s+['\"]([\w.-]+)['\"]", line):
                axis = m.group(1)
            m = re.search(r"(?:^|\s)values\b\s*(.*)", line)
            if axis and (m or listing):
                rest = m.group(1) if m else line
                for value in re.findall(r"['\"]([^'\"]+)['\"]", rest):
                    found.candidate(f"ci:{rel}:{axis}={value}", "ci", [f"{axis}={value}"], rel, n, note="CI の行列の軸")
                listing = rest.rstrip().endswith(",") or not rest.strip()  # 値は行をまたいで並ぶ


def survey_matrix(found: Found, rel: str, lines: list[str], at: int) -> None:
    """1 つの matrix: を候補にする。"""
    parents, depth = [], indent(lines[at])
    for up in range(at - 1, -1, -1):
        text = lines[up]
        if text.strip() and indent(text) < depth:
            depth = indent(text)
            m = re.match(r"\s*(?:-\s+)?[\"']?([\w.-]+)[\"']?\s*:", text)
            if m:
                parents.append(m.group(1))
            if depth == 0:
                break
    job = next((p for p in parents if p not in ("strategy", "parallel")), "job")
    try:
        entries, unread = matrix_entries(lines, at)
    except BROKEN:
        entries, unread = [], [at + 1]
    for line in dict.fromkeys(unread):
        found.notes.append(f"{rel}:{line} の行列（{job}）は、式・別名などで値を読めません。人が確かめてください")
    count: Counter[str] = Counter()
    for axis, value, n in entries:
        count[axis] += 1
        label = str(count[axis]) if axis == "include" else value.split(":", 1)[0] if axis == "leg" else value
        found.candidate(
            f"ci:{rel}:{job}:{axis}={label}",
            "ci",
            [value if axis in ("include", "leg") else f"{axis}={value}"],
            rel,
            n,
            note="CI の行列の 1 つの値。ビルドのオプションは、このジョブの手順を見て人が書く",
        )


# ---- 条件マクロ ------------------------------------------------------------------------------


# 条件そのものではなく、条件を尋ねる側の名前。BUILDFLAG(IS_WIN) は IS_WIN だけを数える（Chromium。#34）
NOT_CONDITIONS = {"defined", "__has_include", "__has_feature", "__has_attribute", "__has_builtin", "BUILDFLAG"}


# GN の target_os の値と、その OS だけの枝を尋ねるマクロ（Chromium の build/build_config.h の書き方）
GN_TARGETS = (("win", "WIN"), ("mac", "MAC"), ("ios", "IOS"), ("android", "ANDROID"), ("chromeos", "CHROMEOS"))
GN_TARGETS += (("fuchsia", "FUCHSIA"),)


def survey_gn_targets(found: Found, count: Counter, first: dict[str, str]) -> None:
    """コードが OS のマクロで分かれているとき、GN の target_os を候補に出す（#235）。

    既定の gn gen が作るのは、動かした機械の OS の構成だけである。ほかの OS の枝は「どの構成でも通らない」に見えるので、
    対象にするか外すかを人に決めてもらう。SDK が要ることが多いので、おすすめにはしない。
    """
    for rel in found.tree.named(".gn"):
        base = posixpath.dirname(rel)
        for target, suffix in GN_TARGETS:
            names = [n for n in (f"IS_{suffix}", f"OS_{suffix}") if count.get(n)]
            if not names:
                continue
            total = sum(count[n] for n in names)
            where, _, line = first[max(names, key=lambda n: count[n])].rpartition(":")
            found.candidate(
                f"gn-target:{posixpath.join(base, target)}",
                "gn",
                [f'--args=target_os="{target}"'],
                where,
                int(line),
                why=f"{'・'.join(names)} で分かれる #if が {total} か所ある",
                note="その OS の SDK と、target_os の対応が要る",
            )


def survey_macros(found: Found) -> list[dict]:
    """#if・#ifdef によく出るマクロの上位と、値を決めている所（ビルドのファイルで名前が出る最初の行）。"""
    tree = found.tree
    count: Counter[str] = Counter()
    first: dict[str, str] = {}
    for rel in tree.files:
        if not rel.lower().endswith(C_EXT + H_EXT):
            continue
        lines = tree.lines(rel)
        for i, line in enumerate(lines):
            m = re.match(r"\s*#\s*(ifdef|ifndef|if|elif|elifdef|elifndef)\b(.*)", line)
            if not m:
                continue
            body = re.sub(r"/\*.*?\*/|//.*|\"[^\"]*\"|<[^<>]*>|/\*.*", " ", m.group(2))
            names = set(re.findall(r"\b[A-Za-z_]\w*", body))
            if m.group(1) == "ifndef" and i + 1 < len(lines):  # インクルードガード
                names = {
                    x for x in names if not re.match(rf"\s*#\s*define\s+{re.escape(x)}\s*(/[/*].*)?$", lines[i + 1])
                }
            for name in names - NOT_CONDITIONS:
                count[name] += 1
                first.setdefault(name, f"{rel}:{i + 1}")
    survey_gn_targets(found, count, first)
    top = sorted(count.items(), key=lambda x: (-x[1], x[0]))[:TOP_MACROS]
    decided = decided_at(found, [name for name, _ in top])
    return [{"name": n, "count": c, "evidence": first[n], "decided": decided.get(n, "")} for n, c in top]


def decided_at(found: Found, names: list[str]) -> dict[str, str]:
    """マクロの名前が、ビルドのファイル（調査で読んだもの）に最初に出る行。"""
    if not names:
        return {}
    rx = re.compile(r"(?<![A-Za-z0-9_])(?:-D)?(" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])")
    out: dict[str, str] = {}
    globs = ("CMakeLists.txt", "*.cmake", "CMakePresets.json", "Makefile*", "*.mk", "GNUmakefile", "configure.ac")
    globs += ("*defconfig", "Kconfig*", "BUILD.gn", "*.gni", "meson.build", "BUILD", "BUILD.bazel", "*.vcxproj")
    for rel in found.tree.named(*globs):
        for n, line in enumerate(found.tree.lines(rel), 1):
            for m in rx.finditer(line):
                out.setdefault(m.group(1), f"{rel}:{n}")
    return out


# ---- まとめ ----------------------------------------------------------------------------------


def survey(root: Path, commit: str, excluded: Callable[[str], bool] = lambda _p: False) -> dict:
    """断面 root を調べた結果。同じ断面からは同じ結果になる（時刻を入れない）。"""
    tree = Tree(root, excluded)
    found = Found(tree)
    for step in (survey_cmake, survey_kconfig, survey_make, survey_other, survey_typescript, survey_ci):
        step(found)
    macros = survey_macros(found)
    if tree.unread:
        shown = "、".join(sorted(set(tree.unread))[:5])
        found.notes.append(f"大きすぎて読まなかったファイルが {len(set(tree.unread))} 件あります（{shown} など）")
    return {
        "source_commit": commit,
        "systems": found.systems,
        "candidates": found.candidates,
        "switches": found.switches,
        "macros": macros,
        "bundled": dict(sorted(tree.bundled.items())),
        "notes": found.notes,
        "files": {"c_cpp": tree.count(C_EXT), "typescript": tree.count(TS_EXT)},
    }


def cell(text: object) -> str:
    """表のセルに入れられる形（解析対象の文字列で表や見出しが崩れないように）。"""
    return atlas_unit.table_cell(str(text).replace("`", "'")).replace("[", "\\[")


def code(text: object) -> str:
    s = atlas_unit.code_cell(str(text).replace("`", "'"))
    return f"`{s}`" if s else ""


def render(result: dict, answers_file: str) -> str:
    """人に確認を依頼する文書（候補・おすすめ・根拠・決めること）。"""
    cands = result["candidates"]
    out = [
        "# 構成の候補（セットアップ時の調査）",
        "",
        "`atlas_run.py survey scan` が断面を読んで作った。ビルドは走らせていない。",
        "確定した後も、何を見て決めたかの記録として残す。手で直さない（直すのは回答のファイル）。",
        "",
        f"- 断面: `{result['source_commit']}`",
        f"- C/C++ の翻訳単位になりうるファイル: {result['files']['c_cpp']} 件 / TypeScript のファイル: "
        f"{result['files']['typescript']} 件",
        "",
        "## 決めること",
        "",
        f"回答は `{answers_file}` に書き、`atlas_run.py survey confirm --by <名前>` で確定する。",
        "",
        "1. どのビルドの仕組みが正本か（下に複数あるとき）。",
        "2. 候補のうち、どれを対象にするか。対象にするものは、名前と、表す製品や用途を書く（`adopt`）。",
        "3. 対象にしないものは、理由を書く（`exclude`。`ci:*` のようにまとめて書ける）。",
        "4. 候補に無い構成（社内の手順書にだけあるなど）があれば、ビルドのオプションを書いて足す（`add`）。",
        "",
        "構成が増えるほど、構成ビューの作成と、構成で変わる範囲の確認の手間が増える。",
        "",
        "## 見分けたビルドの仕組み",
        "",
    ]
    if result["systems"]:
        out += ["| 仕組み | 根拠 | 注 |", "|--------|------|----|"]
        out += [f"| {cell(s['system'])} | {code(s['evidence'])} | {cell(s['note'])} |" for s in result["systems"]]
    else:
        out.append("見分けられなかった。ビルドの方法を人が調べて、`add` で構成を足す。")
    out += ["", f"## 候補（{len(cands)} 件）", ""]
    if cands:
        out += [
            "「ファイル数」は、その仕組みの場所の下にあるソースの数で、翻訳単位の数の上限のめやす"
            "（構成ごとの正しい数は `compile_commands.json` を作ってから分かる）。",
            "",
            "| 候補 | ビルドのオプション | ファイル数 | おすすめ | 根拠 | 注 |",
            "|------|--------------------|-----------:|----------|------|----|",
        ]
        for c in cands:
            advice = f"対象にする: {cell(c['why'])}" if c["recommended"] else "人が選ぶ"
            size = "" if c["sources"] is None else c["sources"]
            options = code(" ".join(c["options"]))
            out.append(
                f"| {code(c['id'])} | {options} | {size} | {advice} | {code(c['evidence'])} | {cell(c['note'])} |"
            )
    else:
        out.append("見つからなかった。構成は `add` で足す。")
    out += ["", "## 切り替え（候補の値を決める材料）", ""]
    if result["switches"]:
        kinds = Counter(s["kind"] for s in result["switches"])
        out += ["種類ごとの数: " + "、".join(f"{k} {n}" for k, n in sorted(kinds.items())), ""]
        out += ["| 種類 | 名前 | 既定・条件 | 根拠 |", "|------|------|------------|------|"]
        for s in result["switches"][:LIST_MAX]:
            out.append(f"| {s['kind']} | {code(s['name'])} | {code(s['value'])} | {code(s['evidence'])} |")
        if len(result["switches"]) > LIST_MAX:
            out += ["", f"ほか {len(result['switches']) - LIST_MAX} 件（JSON に全部ある）。"]
    else:
        out.append("見つからなかった。")
    out += ["", f"## よく出る条件マクロ（上位 {TOP_MACROS}）", ""]
    if result["macros"]:
        out += ["| マクロ | `#if` などの数 | 最初の場所 | ビルドのファイルで最初に出る所 |", "|---|---:|---|---|"]
        for m in result["macros"]:
            decided = code(m["decided"]) or "見つからない"
            out.append(f"| {code(m['name'])} | {m['count']} | {code(m['evidence'])} | {decided} |")
    else:
        out.append("C/C++ の条件付きコンパイルは見つからなかった。")
    if result["bundled"]:
        out += ["", "## 調べていない置き場（同梱された他のプロジェクト・生成物）", ""]
        out += [f"- {code(d)}（{n} ファイル）" for d, n in result["bundled"].items()]
    if result["notes"]:
        out += ["", "## 注意", ""] + [f"- {cell(n)}" for n in result["notes"]]
    return "\n".join(out) + "\n"


# ---- 人の回答 --------------------------------------------------------------------------------

ADOPT_KEYS = {"candidate", "name", "meaning", "build", "options", "compiler", "note"}
ADD_KEYS = {"name", "meaning", "build", "options", "compiler", "note"}


def answers_template(result: dict) -> dict:
    """回答のひな形。おすすめを adopt に、ほかを種類ごとの exclude に並べる。空の欄は人が埋めないと確定できない。"""
    adopt = [{"candidate": c["id"], "name": "", "meaning": ""} for c in result["candidates"] if c["recommended"]]
    kinds = dict.fromkeys(c["id"].split(":", 1)[0] for c in result["candidates"] if not c["recommended"])
    return {
        "build_system": "",
        "adopt": adopt,
        "exclude": [{"match": f"{k}:*", "reason": ""} for k in kinds],
        "add": [],
        "drop": [],
    }


def rows_of(answers: dict, key: str, allowed: set[str]) -> list[dict]:
    rows = answers.get(key, [])
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise SurveyError(f"回答の {key} は、{{…}} の並びで書いてください")
    for r in rows:
        unknown = sorted(set(r) - allowed)
        if unknown:
            raise SurveyError(
                f"回答の {key} に知らない欄があります: {', '.join(unknown)}（{', '.join(sorted(allowed))}）"
            )
    return rows


def text_of(row: dict, key: str, where: str) -> str:
    value = row.get(key, "")
    if not isinstance(value, str) or not value.strip():
        raise SurveyError(f"{where} の {key} が空です")
    return " ".join(value.split())


def one_config(row: dict, where: str, candidate: dict | None) -> tuple[str, dict]:
    name = text_of(row, "name", where)
    if not NAME_RE.match(name) or name == "all":
        raise SurveyError(f"{where}: 構成の名前は英数字と _ . - で書いてください（all は使えません）: {name}")
    entry: dict = {"meaning": text_of(row, "meaning", where)}
    build = row.get("build") or (candidate or {}).get("build", "")
    options = row.get("options", (candidate or {}).get("options"))
    if candidate is not None and candidate["build"] == "ci" and not ("build" in row and "options" in row):
        raise SurveyError(
            f"{where}: CI の行列の値からは、ビルドのオプションは決まりません。build と options を書いてください"
        )
    if not isinstance(build, str) or not build:
        raise SurveyError(f"{where} の build（cmake・make など）が空です")
    if not isinstance(options, list) or any(not isinstance(o, str) for o in options):
        raise SurveyError(f'{where} の options は ["-DX=ON"] のように文字列の並びで書いてください（無ければ []）')
    entry.update({"build": build, "options": options})
    entry.update({k: str(row[k]) for k in ("compiler", "note") if row.get(k)})
    if candidate is not None:
        entry["candidate"] = candidate["id"]
        entry["evidence"] = candidate["evidence"]
    return name, entry


def decide(result: dict, answers: dict, before: Iterable[str] = ()) -> dict:
    """回答を候補と突き合わせる。どの候補も「採る」か「理由つきで外す」のどちらかになるまで確定しない。

    before は前に確定した構成の名前。減るものには drop の理由が要る（HOLD-1。GP-106）。
    """
    if not isinstance(answers, dict):
        raise SurveyError("回答は {…} で書いてください")
    unknown = sorted(set(answers) - {"build_system", "adopt", "exclude", "add", "drop"})
    if unknown:
        raise SurveyError(f"回答に知らない欄があります: {', '.join(unknown)}")
    candidates = {c["id"]: c for c in result["candidates"]}
    configs: dict[str, dict] = {}

    def add(name: str, entry: dict, where: str) -> None:
        if name.lower() in {n.lower() for n in configs}:  # 構成ごとのディレクトリを作るので、大文字小文字の違いも避ける
            raise SurveyError(f"{where}: 構成の名前が重なっています: {name}")
        configs[name] = entry

    adopted: set[str] = set()
    for i, row in enumerate(rows_of(answers, "adopt", ADOPT_KEYS), 1):
        cid = row.get("candidate", "")
        if not isinstance(cid, str):
            raise SurveyError(f"adopt の {i} 件目の candidate は文字列で書いてください")
        where = f"adopt の {i} 件目（{cid}）"
        if cid not in candidates:
            raise SurveyError(f"{where}: 候補にありません。候補に無い構成は add に書いてください")
        add(*one_config(row, where, candidates[cid]), where)
        adopted.add(cid)  # 1 つの候補から、オプションを足した 2 つの構成を作ってもよい
    for i, row in enumerate(rows_of(answers, "add", ADD_KEYS), 1):
        where = f"add の {i} 件目"
        add(*one_config(row, where, None), where)
    excluded: dict[str, str] = {}
    for i, row in enumerate(rows_of(answers, "exclude", {"match", "reason"}), 1):
        match = row.get("match", "")
        # 候補の ID はパスを含み [ ] もありうるので、書いたとおりの一致を先に見る
        hits = [c for c in candidates if c == match or fnmatch.fnmatchcase(c, str(match))]
        if not hits:
            raise SurveyError(f"exclude の {i} 件目（{match}）に合う候補がありません")
        left = [c for c in hits if c not in adopted and c not in excluded]
        if left:
            reason = text_of(row, "reason", f"exclude の {i} 件目（{match}）")
            excluded.update(dict.fromkeys(left, reason))
    missing = [c for c in candidates if c not in adopted and c not in excluded]
    if missing:
        more = f" ほか {len(missing) - 10} 件" if len(missing) > 10 else ""
        raise SurveyError(f"採否の決まっていない候補があります: {', '.join(missing[:10])}{more}")
    if not configs:
        raise SurveyError("対象にする構成が 1 つもありません")
    drops = {}
    for i, row in enumerate(rows_of(answers, "drop", {"name", "reason"}), 1):
        drops[text_of(row, "name", f"drop の {i} 件目")] = text_of(row, "reason", f"drop の {i} 件目")
    gone = sorted(set(before) - set(configs))
    silent = [n for n in gone if n not in drops]
    if silent:
        raise SurveyError(
            f"前に確定した構成が減ります: {', '.join(silent)}。分母を縮める判断なので（HOLD-1）、"
            "drop に name と reason を書いてください"
        )
    extra = sorted(set(drops) - set(gone))
    if extra:
        raise SurveyError(f"drop に、減っていない構成があります: {', '.join(extra)}")
    systems = list(dict.fromkeys(s["system"] for s in result["systems"]))
    system = answers.get("build_system", "")
    if len(systems) > 1 and (not isinstance(system, str) or not system.strip()):
        raise SurveyError(
            f"ビルドの仕組みが複数あります（{'、'.join(systems)}）。どれが正本かを build_system に書いてください"
        )
    return {
        "configurations": configs,
        "excluded": excluded,
        "dropped": drops,
        "build_system": " ".join(str(system).split()) or "".join(systems[:1]),
    }


def render_confirmed(lock: dict, candidates_file: str, decisions_file: str) -> str:
    """確定した構成の一覧（人が読む正本）。"""
    survey_part = lock["survey"]
    out = [
        "# 構成の一覧（確定）",
        "",
        "`atlas_run.py survey confirm` が人の回答から作った。機械が読む形は `configurations.lock.json`。",
        "変えるときは、`start setup` で走行を始め、回答を直して確定し直す。",
        "",
        f"- 断面: `{lock['source_commit']}`",
        f"- 正本のビルドの仕組み: {cell(survey_part['build_system']) or '（見分けられなかった）'}",
        f"- 確定した人: {cell(lock['confirmed_by'])}（{lock['confirmed_at']}）",
        f"- 調べた候補: [{posixpath.basename(candidates_file)}]({posixpath.basename(candidates_file)})",
        "",
        "| 構成 | 意味 | ビルド | オプション | もとの候補 | 注 |",
        "|------|------|--------|------------|------------|----|",
    ]
    for name, c in lock["configurations"].items():
        origin = f"{code(c['candidate'])}（{code(c['evidence'])}）" if c.get("candidate") else "人が足した"
        note = " ".join(x for x in (c.get("compiler", ""), c.get("note", "")) if x)
        out.append(
            f"| {code(name)} | {cell(c['meaning'])} | {cell(c['build'])} | {code(' '.join(c['options']))} | {origin} "
            f"| {cell(note)} |"
        )
    n = len(survey_part["excluded"])
    if n:
        file = posixpath.basename(decisions_file)
        out += ["", f"対象から外した候補は {n} 件。理由は [{file}]({file}) の {survey_part['adr']}。"]
    return "\n".join(out) + "\n"


def excluded_adr(decision: dict, by: str) -> str:
    """外した候補の ADR の本文（見出しと判断日を除く）。外したものが無ければ空。"""
    excluded = decision["excluded"]
    if not excluded:
        return ""
    out = [
        f"- **決めた人**: {cell(by)}",
        f"- **背景**: セットアップ時の調査で見つけた候補のうち、{len(excluded)} 件を対象にしない",
        "- **決定**: 次の候補を対象から外す（後から足すときは、`start setup` で確定し直す）",
    ]
    by_reason: dict[str, list[str]] = {}
    for cid, reason in excluded.items():
        by_reason.setdefault(reason, []).append(cid)
    for reason, ids in by_reason.items():
        out.append(f"  - 理由: {cell(reason)}")
        out += [f"    - {code(c)}" for c in ids]
    out.append("- **影響**: 外した候補だけで通る範囲の知識は作らない")
    return "\n".join(out) + "\n"


def dropped_adr(decision: dict, by: str) -> str:
    """前に確定した構成を減らす ADR の本文。完了のゲート（#44）が「分母から外す」の行を読む。"""
    dropped = decision["dropped"]
    if not dropped:
        return ""
    out = [f"- **決めた人**: {cell(by)}", "- **理由**:"]
    out += [f"  - {code(n)}: {cell(r)}" for n, r in sorted(dropped.items())]
    out.append("- **影響**: 外した構成だけで通る範囲の知識は、更新しない")
    out.append("- **分母から外す**: " + " ".join(f"config:{n}" for n in sorted(dropped)))
    return "\n".join(out) + "\n"
