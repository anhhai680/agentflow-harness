"""graph_manifest: dependencies from pyproject.toml, requirements*.txt and package.json, and facts `check_facts` always accepts."""

from __future__ import annotations

import json
import time

from agentflow import graph_model as gm
from agentflow.graph_manifest import extract


def _roundtrip(path: str, data: bytes) -> gm.Facts:
    """The facts for `data`, proven to pass `check_facts` unchanged."""
    facts = extract(path, data)
    checked = gm.check_facts(gm.to_json(facts), "manifest", data.count(b"\n") + 1)
    assert checked == facts
    return facts


def test_manifests():
    py = _roundtrip(
        "pyproject.toml",
        b'[project]\nname = "My_Pkg"\ndependencies = ["PyYAML>=6", "requests[socks] ; python_version<\\"4\\""]\n[project.optional-dependencies]\ndev = ["pytest"]\n',
    )
    assert (py.package, py.ecosystem) == ("my-pkg", "pypi")
    assert [(d.name, d.group) for d in py.deps] == [("pyyaml", "runtime"), ("requests", "runtime"), ("pytest", "optional")]
    js = _roundtrip("web/package.json", b'{"name": "@acme/web", "dependencies": {"react": "^19"}, "devDependencies": {"vitest": "1"}}')
    assert (js.package, js.ecosystem) == ("@acme/web", "npm")
    assert [(d.name, d.spec, d.group) for d in js.deps] == [("react", "^19", "runtime"), ("vitest", "1", "dev")]
    req = _roundtrip("requirements-dev.txt", b"# c\n-r base.txt\nruff==0.17.4\n\n")
    assert [(d.name, d.spec) for d in req.deps] == [("ruff", "==0.17.4")]
    assert (req.package, req.ecosystem) == ("", "pypi")


def test_pyproject_requirements():
    data = (
        b'[project]\nname = "x"\ndependencies = [\n "Zope.Interface>=5,<6", "a_b__c ==1.0", "pkg (>=1.0)", "bare", "url @ https://h/p.whl",\n'
        b' "env>=1; python_version < \\"3.12\\" and extra == \\"x\\"", "spaced >= 1 , < 2",\n]\n'
    )
    f = _roundtrip("pyproject.toml", data)
    assert [(d.name, d.spec) for d in f.deps] == [
        ("zope-interface", ">=5,<6"), ("a-b-c", "==1.0"), ("pkg", ">=1.0"), ("bare", ""), ("url", "@ https://h/p.whl"), ("env", ">=1"), ("spaced", ">= 1 , < 2"),
    ]  # fmt: skip
    assert f.notes == ()


def test_pyproject_without_project_table_and_name_cases():
    f = _roundtrip("pyproject.toml", b'[tool.x]\na = 1\n')
    assert f == gm.Facts(lang="manifest", ecosystem="pypi", notes=("pyproject.toml has no [project] table",))
    g = _roundtrip("pyproject.toml", b'[project]\ndynamic = ["version"]\n')
    assert (g.package, g.deps, g.notes) == ("", (), ())
    h = _roundtrip("pyproject.toml", "[project]\nname = \"café\"\n".encode())
    assert h.package == "" and len(h.notes) == 1
    assert _roundtrip("pyproject.toml", b"\xef\xbb\xbf[project]\nname = \"a.b\"\n").package == "a-b"


def test_dependency_name_with_a_space_is_dropped():
    f = _roundtrip("pyproject.toml", b'[project]\ndependencies = ["bad name>=1", "ok>=1", "-e .", "", 3, "caf\\u00e9>=1", "x[unclosed"]\n')
    assert [d.name for d in f.deps] == ["ok"]
    assert len(f.notes) == 1 and f.notes[0].startswith("dropped 6 dependencies")
    g = _roundtrip("package.json", b'{"dependencies": {"bad name": "1", "good": "1", "num": 3, "caf\\u00e9": "1"}}')
    assert [d.name for d in g.deps] == ["good"] and g.notes[0].startswith("dropped 3 dependencies")


def test_malformed_manifests_give_empty_with_a_note():
    for path, data in (
        ("package.json", b'["a", "b"]'),
        ("package.json", b"not json"),
        ("package.json", b'{"dependencies": "react"}'),
        ("package.json", b'{"name": "x", "devDependencies": ["a"]}'),
        ("package.json", b"\xff"),
        ("package.json", b"[" * 100_000),
        ("pyproject.toml", b"[project\nname = 1"),
        ("pyproject.toml", b'[project]\ndependencies = "requests"\n'),
        ("pyproject.toml", b"[project.optional-dependencies]\ndev = 1\n"),
        ("pyproject.toml", b"project = 1\n"),
        ("pyproject.toml", b"\xff"),
        ("pyproject.toml", b"a = " + b"[" * 100_000),
        ("setup.cfg", b"[metadata]\n"),
    ):
        f = _roundtrip(path, data)
        assert f.deps == () and f.package == "" and len(f.notes) == 1 and f.notes[0], (path, data[:20])
        assert f == gm.empty("manifest", f.notes[0])


def test_requirements_txt():
    data = (
        b"# comment\n-r base.txt\n--index-url https://x\n-e .\n\n  Django_REST.framework >= 3.0  # why\nrequests[socks]==2.0 ; python_version<'4'\n"
        b"flask==1.0 \\\n    --hash=sha256:abc \\\n    --hash=sha256:def\nlast\n./local\ngit+https://h/x.git#egg=x\n"
    )
    f = _roundtrip("requirements.txt", data)
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("django-rest-framework", ">= 3.0", "runtime"), ("requests", "==2.0", "runtime"), ("flask", "==1.0", "runtime"), ("last", "", "runtime"),
    ]  # fmt: skip
    assert len(f.notes) == 1 and f.notes[0].startswith("dropped 2 dependencies")
    assert [d.group for d in _roundtrip("sub/requirements-test.txt", b"pytest\n").deps] == ["dev"]
    assert _roundtrip("requirements.txt", b"a==1\r\nb==2\r\n").deps == (gm.Dep("a", "==1", "runtime"), gm.Dep("b", "==2", "runtime"))
    assert _roundtrip("requirements.txt", b"").deps == ()


def test_package_json_groups():
    f = _roundtrip(
        "package.json",
        json.dumps(
            {
                "name": "no spaces here",
                "dependencies": {"a": "1"},
                "devDependencies": {"b": "2"},
                "optionalDependencies": {"c": "3"},
                "peerDependencies": {"d": "4", "@s/e": "workspace:*"},
            }
        ).encode(),
    )
    assert f.package == "" and len(f.notes) == 1
    assert [(d.name, d.group) for d in f.deps] == [("a", "runtime"), ("b", "dev"), ("c", "optional"), ("d", "optional"), ("@s/e", "optional")]
    assert _roundtrip("package.json", b"{}") == gm.Facts(lang="manifest", ecosystem="npm")


def test_many_dependencies_are_cut():
    f = _roundtrip("requirements.txt", b"".join(b"p%d==1\n" % i for i in range(3000)))
    assert len(f.deps) == gm.MAX_DEPS and f.notes == (f"cut dependencies to {gm.MAX_DEPS}",)
    g = _roundtrip("package.json", json.dumps({"dependencies": {f"p{i}": "1" for i in range(3000)}}).encode())
    assert len(g.deps) == gm.MAX_DEPS and len(g.notes) == 1


def test_long_specs_and_hostile_lines():
    f = _roundtrip("requirements.txt", b"a==" + b"1" * 5000 + b"\n")
    assert len(f.deps[0].spec) == gm.NAME_MAX
    assert _roundtrip("requirements.txt", b"a" * 500 + b"==1\n").deps == ()  # a name past 200 characters
    for line in (b"a" + b" " * 300_000 + b"x", b"a[" * 100_000, b" --" * 100_000 + b"a", b"\\\n" * 100_000):
        _roundtrip("requirements.txt", line + b"\n")


def test_url_credentials_never_reach_the_facts():
    py = _roundtrip(
        "pyproject.toml",
        b'[project]\ndependencies = ["a @ git+https://user:SECRETTOKEN@host.example/org/a.git@v1.0#egg=a", "b @ https://SECRETTOKEN@host.example/b.whl", "c @ https://host.example/c@v2"]\n',
    )
    assert [(d.name, d.spec) for d in py.deps] == [
        ("a", "@ git+https://host.example/org/a.git@v1.0#egg=a"), ("b", "@ https://host.example/b.whl"), ("c", "@ https://host.example/c@v2"),
    ]  # fmt: skip
    req = _roundtrip("requirements.txt", b"a @ git+https://user:SECRETTOKEN@host.example/a.git\nb @ https://SECRETTOKEN@host.example/b.whl\n")
    assert [d.spec for d in req.deps] == ["@ git+https://host.example/a.git", "@ https://host.example/b.whl"]
    js = _roundtrip(
        "package.json",
        b'{"name": "@acme/web", "dependencies": {"a": "git+https://user:SECRETTOKEN@host.example/a.git#v1.0", "b": "https://SECRETTOKEN@host.example/b.tgz", "@acme/c": "^1"}}',
    )
    assert [(d.name, d.spec) for d in js.deps] == [("a", "git+https://host.example/a.git#v1.0"), ("b", "https://host.example/b.tgz"), ("@acme/c", "^1")]
    assert js.package == "@acme/web"
    for facts in (py, req, js):
        assert "SECRETTOKEN" not in json.dumps(gm.to_json(facts))


def test_a_password_with_an_at_sign_leaves_no_part_in_the_facts():
    py = _roundtrip("pyproject.toml", b'[project]\ndependencies = ["a @ https://user:pw1@pw2@host.example/x.git@v1", "b @ https://pw3@pw4@host.example/b.whl"]\n')
    req = _roundtrip("requirements.txt", b"a @ https://user:pw1@pw2@host.example/x.git@v1\n")
    js = _roundtrip("package.json", b'{"dependencies": {"a": "git+https://user:pw1@pw2@host.example/x.git#v1", "b": "https://pw3@pw4@host.example/b.tgz"}}')
    assert [d.spec for d in py.deps] == ["@ https://host.example/x.git@v1", "@ https://host.example/b.whl"]
    assert [d.spec for d in req.deps] == ["@ https://host.example/x.git@v1"]
    assert [d.spec for d in js.deps] == ["git+https://host.example/x.git#v1", "https://host.example/b.tgz"]
    for facts in (py, req, js):
        dump = json.dumps(gm.to_json(facts))
        assert not any(part in dump for part in ("pw1", "pw2", "pw3", "pw4", "user"))


def test_requirement_continuations_are_linear_and_flushed_at_the_end():
    import time

    big = b"flask==1 \\\n" + b"\\\n" * 1_000_000
    start = time.monotonic()
    f = _roundtrip("requirements.txt", big)
    assert time.monotonic() - start < 1.0
    assert [(d.name, d.spec) for d in f.deps] == [("flask", "==1")]
    many = b"".join(b"pkg%d==1 \\\n    --hash=sha256:abc\n" % i for i in range(100_000)) + b"last==2\n"
    start = time.monotonic()
    g = _roundtrip("requirements.txt", many)
    assert time.monotonic() - start < 2.0 and len(g.deps) == gm.MAX_DEPS
    assert [(d.name, d.spec) for d in _roundtrip("requirements.txt", b"a==1\nflask==1 \\").deps] == [("a", "==1"), ("flask", "==1")]
    assert [d.name for d in _roundtrip("requirements.txt", b"a \\\n  ==1\nb\n").deps] == ["a", "b"]


CSPROJ = b"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><PackageId>Acme.Billing</PackageId></PropertyGroup>
  <ItemGroup Condition="'$(Configuration)'=='Debug'">
    <PackageReference Include="Serilog" Version="$(SerilogVersion)" />
    <PackageReference Include="StyleCop.Analyzers" PrivateAssets="All"><Version>1.1.118</Version></PackageReference>
    <ProjectReference Include="..\\Acme.Core\\Acme.Core.csproj" />
  </ItemGroup>
</Project>"""


def test_csproj():
    f = _roundtrip("src2/Acme.Billing/Acme.Billing.csproj", CSPROJ)
    assert (f.package, f.ecosystem) == ("Acme.Billing", "nuget")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("Serilog", "$(SerilogVersion)", "runtime"),
        ("StyleCop.Analyzers", "1.1.118", "dev"),
    ]
    assert [(link.target, link.line) for link in f.links] == [("../Acme.Core/Acme.Core.csproj", 6)]


def test_csproj_package_falls_back_to_assembly_name_then_the_stem():
    assert _roundtrip("a/X.csproj", b"<Project><PropertyGroup><AssemblyName>Asm.X</AssemblyName></PropertyGroup></Project>").package == "Asm.X"
    assert _roundtrip("a/Plain.Name.csproj", b"<Project/>").package == "Plain.Name"
    unusable = b"<Project><PropertyGroup><PackageId>$(MSBuildProjectName)</PackageId></PropertyGroup></Project>"
    f = _roundtrip("a/Stem.csproj", unusable)
    assert f.package == "Stem" and f.notes


def test_csproj_credentials_and_unusable_records():
    f = _roundtrip("a/X.csproj", b'<Project><ItemGroup><PackageReference Include="Feed" Version="https://u:tok@feed/x"/></ItemGroup></Project>')
    assert [(d.name, d.spec) for d in f.deps] == [("Feed", "https://feed/x")]
    body = (
        b'<Project><ItemGroup><PackageReference Include="$(Name)" Version="1"/><PackageReference Update="Only"/>'
        b'<PackageReference Include="Bare"/><ProjectReference Include="C:\\abs\\x.csproj"/><ProjectReference Include="..\\..\\ok\\y.csproj"/>'
        b"</ItemGroup></Project>"
    )
    f = _roundtrip("a/X.csproj", body)
    assert [(d.name, d.spec) for d in f.deps] == [("Bare", "")]
    assert [link.target for link in f.links] == ["../../ok/y.csproj"]
    assert any("dropped" in n for n in f.notes)


def test_directory_packages_props():
    f = _roundtrip(
        "Directory.Packages.props",
        b'<Project><ItemGroup><PackageVersion Include="Serilog" Version="3.1.1"/>'
        b'<GlobalPackageReference Include="StyleCop.Analyzers" Version="1.2"/></ItemGroup></Project>',
    )
    assert (f.package, f.ecosystem) == ("", "nuget")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [("Serilog", "3.1.1", "runtime"), ("StyleCop.Analyzers", "1.2", "dev")]


POM = b"""<project xmlns="http://maven.apache.org/POM/4.0.0">
  <parent><groupId>org.acme</groupId><artifactId>parent</artifactId><version>1</version></parent>
  <artifactId>billing</artifactId>
  <dependencyManagement><dependencies><dependency><groupId>x</groupId><artifactId>managed</artifactId></dependency></dependencies></dependencyManagement>
  <dependencies>
    <dependency><groupId>org.acme</groupId><artifactId>core</artifactId><version>${project.version}</version></dependency>
    <dependency><groupId>junit</groupId><artifactId>junit</artifactId><version>4.13.2</version><scope>test</scope></dependency>
    <dependency><groupId>javax.servlet</groupId><artifactId>servlet-api</artifactId><scope>provided</scope></dependency>
  </dependencies>
</project>"""


def test_pom():
    f = _roundtrip("billing/pom.xml", POM)
    assert (f.package, f.ecosystem) == ("org.acme:billing", "maven")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("org.acme:core", "${project.version}", "runtime"),
        ("junit:junit", "4.13.2", "dev"),
        ("javax.servlet:servlet-api", "", "optional"),
    ]


def test_pom_optional_plugins_and_placeholders():
    body = (
        b"<project><groupId>g</groupId><artifactId>a</artifactId>"
        b"<build><plugins><plugin><dependencies><dependency><groupId>p</groupId><artifactId>q</artifactId></dependency></dependencies></plugin></plugins></build>"
        b"<dependencies>"
        b"<dependency><groupId>${project.groupId}</groupId><artifactId>self</artifactId></dependency>"
        b"<dependency><groupId>o</groupId><artifactId>opt</artifactId><optional>true</optional></dependency>"
        b"<dependency><groupId>only</groupId></dependency>"
        b"</dependencies></project>"
    )
    f = _roundtrip("pom.xml", body)
    assert f.package == "g:a"
    assert [(d.name, d.group) for d in f.deps] == [("o:opt", "optional")]
    assert any("dropped 2" in n for n in f.notes)


def test_pom_with_an_unusable_package_is_kept_with_a_note():
    f = _roundtrip("pom.xml", b"<project><groupId>${g}</groupId><artifactId>a</artifactId></project>")
    assert f.package == "" and f.notes


def test_xml_manifests_refuse_a_dtd_and_malformed_input():
    assert extract("pom.xml", b"<project>\n<a>\n</project>") == gm.empty("manifest", "xml is not well formed (line 3)")
    assert extract("a.csproj", b'<!DOCTYPE p [<!ENTITY e "x">]><Project/>') == gm.empty("manifest", "xml declares a DTD")
    assert extract("Directory.Packages.props", b"<Other/>").deps == ()


GOMOD = b"""module example.com/acme/billing

go 1.22

require github.com/google/uuid v1.6.0
require (
\tgolang.org/x/sync v0.7.0 // indirect
\texample.com/acme/core v0.0.0-00010101000000-000000000000
)
replace example.com/acme/core => ../core
"""


def test_go_mod():
    f = _roundtrip("billing/go.mod", GOMOD)
    assert (f.package, f.ecosystem) == ("example.com/acme/billing", "go")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("github.com/google/uuid", "v1.6.0", "runtime"),
        ("golang.org/x/sync", "v0.7.0", "optional"),
        ("example.com/acme/core", "v0.0.0-00010101000000-000000000000", "runtime"),
    ]


def test_go_mod_ignores_other_directives_and_refuses_bad_paths():
    body = (
        b"// header\r\nmodule \"example.com/q\" // c\r\ntoolchain go1.23\r\n"
        b"exclude (\r\n\tgithub.com/x/y v1.0.0\r\n)\r\n"
        b"replace (\r\n\tgithub.com/a/b => ../b\r\n)\r\n"
        b"retract v1.0.0\r\n"
        b"require (\r\n\t// a comment\r\n\tgithub.com/ok/dep v1.0.0\r\n\tbad/../x v1.0.0\r\n\t\"github.com/q/dep\" v2.0.0 // indirect\r\n)\r\n"
    )
    f = _roundtrip("go.mod", body)
    assert f.package == "example.com/q"
    assert [(d.name, d.group) for d in f.deps] == [("github.com/ok/dep", "runtime"), ("github.com/q/dep", "optional")]
    assert any("dropped 1 dependencies" in n for n in f.notes)


def test_go_mod_with_a_bad_module_path_keeps_the_dependencies():
    f = _roundtrip("go.mod", b"module a/../c\nrequire a.com/b v1\n")
    assert f.package == "" and any("package name" in n for n in f.notes)
    assert [d.name for d in f.deps] == ["a.com/b"]


GRADLE = b"""dependencies {
    implementation("org.acme:core:1.2.0")
    testImplementation 'junit:junit:4.13.2'
    compileOnly "org.projectlombok:lombok"
    implementation(project(":libs:money"))
    implementation(libs.jackson.databind)
}
"""


def test_gradle():
    f = _roundtrip("services/billing/build.gradle.kts", GRADLE)
    assert f.ecosystem == "maven" and f.package == ""
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("org.acme:core", "1.2.0", "runtime"),
        ("junit:junit", "4.13.2", "dev"),
        ("org.projectlombok:lombok", "", "optional"),
    ]
    assert [link.target for link in f.links] == ["../../libs/money/build.gradle", "../../libs/money/build.gradle.kts"]
    assert "1 dependency lines not read (variables, catalogs or plugins)" in f.notes


def test_gradle_configurations_forms_and_root_links():
    body = (
        b"dependencies {\n"
        b"  api 'a:b:1'\n  runtimeOnly(\"c:d:2\")\n  annotationProcessor 'e:f:3'\n  kapt(\"g:h:4\")\n"
        b"  testCompileOnly 'i:j'\n  testRuntimeOnly('k:l:5')\n"
        b"  implementation project(path: ':x')\n"
        b"  testImplementation(project(':y:z'))\n"
        b"  implementationFoo 'not:read:1'\n"
        b"  // implementation 'commented:out:1'\n"
        b"  implementation 'bad name:x:1'\n"
        b"}\n"
    )
    f = _roundtrip("build.gradle", body)
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("a:b", "1", "runtime"), ("c:d", "2", "runtime"), ("e:f", "3", "runtime"), ("g:h", "4", "runtime"),
        ("i:j", "", "dev"), ("k:l", "5", "dev"),
    ]
    assert [(link.target, link.line) for link in f.links] == [
        ("x/build.gradle", 8), ("x/build.gradle.kts", 8), ("y/z/build.gradle", 9), ("y/z/build.gradle.kts", 9)]
    assert "1 dependency lines not read (variables, catalogs or plugins)" in f.notes


def test_gradle_project_paths_that_are_not_paths_are_not_read():
    f = _roundtrip("a/build.gradle", b"implementation(project(\":..:x\"))\nimplementation(project(\":\"))\n")
    assert f.links == ()
    assert "2 dependency lines not read (variables, catalogs or plugins)" in f.notes


def test_hostile_lines_cost_linear_time():
    started = time.monotonic()
    extract("build.gradle", b"implementation '" + b"a:" * 250_000 + b"\n")
    extract("build.gradle", b"implementation(" + b" " * 250_000 + b"\n")
    extract("build.gradle", b"implementation(project(" + b"a" * 250_000 + b"\n")
    extract("go.mod", b"require " + b"a" * 500_000 + b"\n")
    extract("go.mod", b"require (\n" + b" \t" * 250_000 + b"\n)\n")
    assert time.monotonic() - started < 1.0


def test_gradle_with_carriage_return_only_endings_keeps_its_facts():
    data = b"implementation 'a:b:1'\rimplementation(project(':q'))\r"
    f = _roundtrip("build.gradle", data)  # the round trip fails if a line number passes the file's newline count
    assert [(d.name, d.spec) for d in f.deps] == [("a:b", "1")]
    assert all(link.line == 1 for link in f.links)


def test_go_mod_splits_on_newlines_only():
    for odd in ("\u2028", "\x85", "\x0b", "\x0c", "\u2029"):
        data = f"module a/b{odd}require evil.com/x v1\nrequire ok.com/y v2\r\n".encode()
        f = _roundtrip("go.mod", data)
        assert [d.name for d in f.deps] == ["ok.com/y"], odd
    crlf = _roundtrip("go.mod", b"module a/b\r\nrequire (\r\n\tc.com/d v1 // indirect\r\n)\r\n")
    assert (crlf.package, [(d.name, d.group) for d in crlf.deps]) == ("a/b", [("c.com/d", "optional")])


def test_xml_manifests_with_carriage_return_only_endings_keep_their_facts():
    lone = b'<Project>\r<ItemGroup>\r<PackageReference Include="A" Version="1"/>\r<ProjectReference Include="..\\q\\Q.csproj"/>\r</ItemGroup>\r</Project>'
    f = _roundtrip("a/X.csproj", lone)  # the round trip fails if a line number passes the file's newline count
    assert [(link.target, link.line) for link in f.links] == [("../q/Q.csproj", 1)]
    assert [d.name for d in f.deps] == ["A"]
    stray = b'<Project>\n<ItemGroup>\r\r<ProjectReference Include="../q/Q.csproj"/>\n</ItemGroup>\n</Project>'
    f = _roundtrip("a/X.csproj", stray)
    assert [(link.target, link.line) for link in f.links] == [("../q/Q.csproj", 2)]
    pom = b"<project>\r<groupId>g</groupId>\r<artifactId>a</artifactId>\r<dependencies>\r<dependency><groupId>x</groupId><artifactId>y</artifactId></dependency>\r</dependencies>\r</project>"
    assert [d.name for d in _roundtrip("pom.xml", pom).deps] == ["x:y"]
    props = b'<Project>\r<ItemGroup>\r<PackageVersion Include="S" Version="3"/>\r</ItemGroup>\r</Project>'
    assert [d.name for d in _roundtrip("Directory.Packages.props", props).deps] == ["S"]


def test_manifest_facts_that_would_be_refused_become_an_empty_fact_with_a_note(monkeypatch):
    from agentflow import graph_manifest

    monkeypatch.setattr(graph_manifest, "_csproj", lambda name, data: gm.Facts(lang="manifest", links=(gm.Link("x.csproj", 99),), ecosystem="nuget"))
    f = _roundtrip("a/X.csproj", b"<Project/>")
    assert (f.links, f.deps) == ((), ())
    assert f.notes == ("manifest facts failed the check",)


def test_url_credentials_in_a_dependency_name_never_reach_the_facts():
    gradle = _roundtrip("build.gradle", b'implementation "https://user:s3cret@host/x"\nimplementation "a:b:1"\n')
    assert [d.name for d in gradle.deps] == ["a:b"]
    assert "1 dependency lines not read (variables, catalogs or plugins)" in gradle.notes
    csproj = _roundtrip("a/X.csproj", b'<Project><ItemGroup><PackageReference Include="https://u:pw@h/x" Version="1"/></ItemGroup></Project>')
    assert csproj.deps == () and any("dropped 1 dependencies" in n for n in csproj.notes)
    pom = _roundtrip(
        "pom.xml",
        b"<project><groupId>g</groupId><artifactId>a</artifactId><dependencies>"
        b"<dependency><groupId>https://u:pw@h</groupId><artifactId>x</artifactId></dependency></dependencies></project>",
    )
    assert pom.deps == () and any("dropped 1 dependencies" in n for n in pom.notes)
    for facts, secret in ((gradle, "s3cret"), (csproj, "pw"), (pom, "pw")):
        assert secret not in json.dumps(gm.to_json(facts))
