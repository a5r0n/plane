# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The address parser: every form, both ways, and what it refuses."""

import pytest

from plane.ext.knowledge.addresses import Address, AddressError, covering, parse

pytestmark = pytest.mark.unit

DOCS = {
    "charter": Address("charter"),
    "ACME-12/spec": Address("spec", project="ACME", number=12),
    "ACME-12/design": Address("design", project="ACME", number=12),
    "feature:ACME/step-blocks": Address("feature", project="ACME", name="step-blocks"),
    "repo:my_api.v2/profile": Address("repo", name="my_api.v2"),
    "group:sdks/profile": Address("group", name="sdks"),
    "project:ACME/profile": Address("profile", project="ACME"),
    "project:ACME/product": Address("product", project="ACME"),
    "ref:glossary": Address("reference", name="glossary"),
}
FILES = {
    "repo:api:README.md": Address("file", name="api", path="README.md"),
    "repo:api:docs/a b.md#Testing": Address("file", name="api", path="docs/a b.md", heading="Testing"),
    "repo:api:docs/x.md#C# and F#": Address("file", name="api", path="docs/x.md", heading="C# and F#"),
    "repo:api:src/": Address("file", name="api", path="src/"),
    "repo:api:profile": Address("file", name="api", path="profile"),
}


@pytest.mark.parametrize("text", [*DOCS, *FILES])
def test_parses_and_writes_back(text):
    address = parse(text)
    assert address == {**DOCS, **FILES}[text]
    assert str(address) == text


@pytest.mark.parametrize("text", DOCS)
def test_an_entry_is_its_doc_and_a_key(text):
    address = parse(f"{text}#DN12")
    assert (address.doc, address.key) == (text, "DN12")
    assert str(address) == f"{text}#DN12"


def test_spaces_around_and_paths_are_normalised():
    assert str(parse("  charter#R2\n")) == "charter#R2"
    assert parse("repo:api:./src//app.py").path == "src/app.py"


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        7,
        "nope",
        "charter/R1",
        "charter#",
        "charter#r1",
        "charter#R0",
        "charter#R01",
        "charter#R1#R2",
        "charter#R1\x00",
        "ACME/spec",
        "ACME-0/spec",
        "ACME-١/spec",
        "ACME-12",
        "ACME-12/notes",
        "feature:ACME",
        "feature:ACME/Steps",
        "feature:ACME/steps/blocks",
        "repo:api",
        "repo:/profile",
        "repo:a b/profile",
        "group:sdks/product",
        "project:ACME/spec",
        "ref:",
        "repo:api:",
        "repo:api:/etc/passwd",
        "repo:api:../other/x.py",
        "repo:api:a/../../x.py",
        "repo:api:.",
        "repo:api:a\x00b",
    ],
)
def test_refuses(text):
    with pytest.raises(AddressError):
        parse(text)


def test_covering_names_the_path_and_each_folder_above_it():
    assert covering("a/b/c.py") == ["a", "a/b", "a/b/c.py"]
    assert covering("a/b/") == ["a", "a/b"]
