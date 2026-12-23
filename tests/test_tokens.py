"""orbit.core.tokens and the server's token book."""

from __future__ import annotations

import hashlib

import pytest

from orbit.core import tokens


def test_a_new_token_is_long_random_and_marked():
    first, second = tokens.new_token(), tokens.new_token()
    assert first != second
    assert first.startswith("orbit_")
    assert len(first) >= 40
    assert tokens.looks_like_token(first)


def test_the_hash_is_plain_sha256_of_the_token_text():
    token = tokens.new_token()
    assert tokens.token_hash(token) == hashlib.sha256(token.encode()).hexdigest()


@pytest.mark.parametrize(
    "value", ["", "orbit_", "orbit_short", "Bearer orbit_x", "x" * 60, "orbit_" + "!" * 43]
)
def test_things_that_are_not_tokens_are_refused(value):
    assert not tokens.looks_like_token(value)


def test_the_token_book_loads_roles_and_cells(tmp_path):
    pytest.importorskip("fastapi")
    from orbit.server.auth import TokenBook, TokenError

    agent, operator = tokens.new_token(), tokens.new_token()
    path = tmp_path / "tokens.toml"
    path.write_text(
        f'[[token]]\nsha256 = "{tokens.token_hash(agent)}"\nrole = "agent"\ncell = "slurm-lab"\n'
        f'[[token]]\nsha256 = "{tokens.token_hash(operator)}"\nrole = "operator"\n'
    )
    book = TokenBook.load(path)
    assert book.lookup(agent).role == "agent"
    assert book.lookup(agent).cell == "slurm-lab"
    assert book.lookup(operator).cell is None
    assert book.lookup(tokens.new_token()) is None
    path.write_text('[[token]]\nsha256 = "abc"\nrole = "agent"\ncell = "slurm-lab"\n')
    with pytest.raises(TokenError, match="sha256"):
        TokenBook.load(path)
    path.write_text(f'[[token]]\nsha256 = "{tokens.token_hash(agent)}"\nrole = "root"\n')
    with pytest.raises(TokenError, match="role"):
        TokenBook.load(path)
    path.write_text(f'[[token]]\nsha256 = "{tokens.token_hash(agent)}"\nrole = "agent"\n')
    with pytest.raises(TokenError, match="cell"):
        TokenBook.load(path)
