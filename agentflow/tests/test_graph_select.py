"""graph_select: the state of each tracked path and the language to parse it as."""

from __future__ import annotations

import pytest

from agentflow import graph_select as gs
from agentflow.graph_ignore import Ignore

NONE = Ignore({})


def _state(path, mode="100644", ignore=NONE, exclude=NONE):
    return gs.state(path, mode, ignore=ignore, exclude=exclude)


def test_the_states_are_the_documented_ones():
    assert gs.STATES == ("indexed", "unparsed", "ignored", "secret", "vendored", "excluded", "symlink", "submodule")


def test_a_symlink_named_like_a_secret_is_a_symlink():
    assert _state(".env", "120000") == "symlink"


def test_a_submodule_is_a_submodule_before_anything_else():
    assert _state("node_modules/x", "160000", ignore=Ignore({"": "*\n"})) == "submodule"


@pytest.mark.parametrize(
    "path",
    [".ENV.local", ".env", "a/.env.production", "k.pem", "a/B.KEY", "x.p12", "x.pfx", "x.keystore", "id_rsa", "id_rsa.pub",
     "id_ed25519", "ID_ED25519.pub", "config/credentials.json", "aws_Credentials"],
)
def test_secret_files(path):
    assert _state(path) == "secret"


def test_a_secret_is_secret_even_when_ignored():
    assert _state("a/.env", ignore=Ignore({"": ".env\n"})) == "secret"


@pytest.mark.parametrize("path", ["environment.py", "keyboard.py", "a/envfile", "pem.py", "rsa_id"])
def test_near_misses_are_not_secrets(path):
    assert _state(path) == "indexed"


def test_ignored_comes_before_vendored():
    assert _state("x/node_modules/a.js", ignore=Ignore({"": "node_modules/\n"})) == "ignored"


@pytest.mark.parametrize(
    "path",
    ["x/node_modules/a.js", "vendor/m.go", "a/third_party/b.py", "bower_components/x.js", "l/site-packages/p.py", ".venv/a.py",
     "venv/b.py", "p/__pycache__/m.pyc", "a.min.js", "a/b.min.css", "a.js.map", "x_pb2.py", "x_pb2_grpc.py", "uv.lock",
     "package-lock.json", "pnpm-lock.yaml"],
)
def test_vendored_paths(path):
    assert _state(path) == "vendored"


def test_vendored_comes_before_excluded():
    assert _state("vendor/a.py", exclude=Ignore({"": "vendor/\n"})) == "vendored"


def test_an_exclude_hit_is_excluded():
    assert _state("gen/a.py", exclude=Ignore({"": "gen/\n"})) == "excluded"


def test_a_plain_path_is_indexed():
    assert _state("pkg/a.py") == "indexed"


@pytest.mark.parametrize(
    ("path", "lang"),
    [("a.py", "python"), ("a.ts", "typescript"), ("a.mts", "typescript"), ("a.cts", "typescript"), ("a.tsx", "tsx"),
     ("a.js", "javascript"), ("a.mjs", "javascript"), ("a.cjs", "javascript"), ("a.jsx", "javascript"),
     ("a.md", "markdown"), ("pyproject.toml", "manifest"), ("x/package.json", "manifest"),
     ("requirements.txt", "manifest"), ("req/requirements-dev.txt", "manifest"), ("a.txt", None), ("a.json", None),
     ("Makefile", None), ("a.zig", None), ("pyproject.toml.bak", None)],
)
def test_language(path, lang):
    assert gs.language(path) == lang


@pytest.mark.parametrize(
    ("path", "expected"),
    [("test_a.py", True), ("x/test_a.py", True), ("a_test.py", True), ("a.test.ts", True), ("a.spec.tsx", True),
     ("a.test.js", True), ("a.spec.mjs", True), ("a.test.py", False), ("a.py", False), ("tests/a.py", True),
     ("src_x/__tests__/a.js", True), ("pkg/testing/a.py", False), ("a.spec.md", False), ("contest.py", False)],
)
def test_is_test(path, expected):
    assert gs.is_test(path) is expected


@pytest.mark.parametrize("path,lang", [
    ("db/migrations/001.sql", "schema"), ("src/Migration/x.sql", "schema"), ("app/MIGRATIONS/a.sql", "schema"),
    ("prisma/schema.prisma", "schema"), ("database/migrations/2026_x.php", "schema"),
    ("pkg/database/migrations/tenant/2026_x.php", "schema"),
    ("app/Models/User.php", "php"), ("database/seeders/x.php", "php"), ("scripts/seed.sql", None),
    ("migrations/notes.txt", None), ("migrations.sql", None)])
def test_schema_language(path, lang):
    assert gs.language(path) == lang


def test_parses_markdown_only_in_doc_roots_or_at_the_top():
    assert gs.parses("docs/a.md", ["docs"]) == "markdown"
    assert gs.parses("pkg/notes.md", ["docs"]) is None
    assert gs.parses("README.md", []) == "markdown"
    assert gs.parses("docsx/a.md", ["docs"]) is None
    assert gs.parses("docs/sub/a.md", ["docs/"]) == "markdown"


def test_parses_other_languages_anywhere():
    assert gs.parses("a/b/c.py", []) == "python"
    assert gs.parses("a/notes.txt", ["docs"]) is None


@pytest.mark.parametrize(
    "path,lang",
    [
        ("svc/go.mod", "manifest"), ("App/App.csproj", "manifest"), ("Directory.Packages.props", "manifest"),
        ("pom.xml", "manifest"), ("lib/build.gradle.kts", "manifest"), ("build.gradle", "manifest"),
        ("a/b.go", "go"), ("A/B.cs", "csharp"), ("x/Y.java", "java"), ("m/Main.kt", "kotlin"),
        ("scripts/x.kts", "kotlin"), ("a.rs", "rust"), ("a.rb", "ruby"), ("a.php", "php"), ("a.swift", "swift"),
        ("a.scala", "scala"), ("c/x.c", "c"), ("c/x.h", "c"), ("c/x.cc", "cpp"), ("c/x.cpp", "cpp"),
        ("c/x.cxx", "cpp"), ("c/x.hpp", "cpp"), ("c/x.hh", "cpp"), ("Foo.csproj.user", None),
        ("Views/Home/Index.cshtml", "razor"), ("Components/Cart.razor", "razor"), ("Pages/_Imports.razor", "razor"),
        ("Index.cshtml.cs", "csharp"), ("a.cshtml.txt", None),
    ],
)
def test_new_languages(path, lang):
    assert gs.language(path) == lang


@pytest.mark.parametrize(
    "path",
    ["x/a_test.go", "core/src/test/java/a/B.java", "a/FooTest.java", "a/FooTests.java", "a/FooIT.java",
     "Tests/FooTests.cs", "a/FooTest.cs", "App.UnitTests/Foo.cs", "App.Tests/Foo.cs"],
)
def test_new_test_names(path):
    assert gs.is_test(path)


@pytest.mark.parametrize("path", ["x/attest.go", "a/Testing.java", "src/main/java/Test/A.java", "App/Test.cs.txt", "src/test.java/A.java"])
def test_not_tests(path):
    assert not gs.is_test(path)


@pytest.mark.parametrize(
    "path, lang",
    [("api/openapi.yaml", "openapi"), ("Swagger.JSON", "openapi"), ("docs/billing.openapi.yml", "openapi"),
     ("openapi-v2.yml", "openapi"), ("a/b.proto", "proto"), ("api.yaml", None), ("openapi.txt", None),
     ("my-openapi.yaml", None)],
)
def test_contract_names(path, lang):
    assert gs.language(path) == lang


@pytest.mark.parametrize(
    "path, lang",
    [("envoy.yaml", "envoy"), ("deploy/envoy-docker.yml", "envoy"), ("edge.envoy.json", "envoy"), ("ENVOY.YAML", "envoy"),
     ("envoy-notes.yaml", "envoy"), ("front-envoy.yaml", None), ("config.yaml", None), ("envoy.toml", None),
     ("openapi.envoy.yaml", "openapi")],  # the openapi rule is checked first
)
def test_envoy_files_are_chosen_by_name(path, lang):
    assert gs.language(path) == lang
