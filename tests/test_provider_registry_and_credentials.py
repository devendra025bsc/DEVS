"""Offline checks for provider registration and session-scoped credential handling."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import data_fetcher as dfx
from data_sources import source_manager as sm


def test_requested_provider_adapters_are_registered_with_correct_scope():
    expected = {"GPS_TEC", "CDDIS", "BKG", "CODE", "IGN", "EARTHSCOPE", "SOPAC"}
    assert expected <= set(sm.REGISTRY)
    for key in expected:
        assert sm.REGISTRY[key].status == sm.IMPLEMENTED
    assert sm.REGISTRY["CODE"].products.keys() >= {"satellite DCB", "IONEX GIM"}
    assert "not a station RINEX" in sm.REGISTRY["CODE"].note
    assert sm.REGISTRY["CDDIS"].needs_auth
    assert sm.REGISTRY["EARTHSCOPE"].needs_auth
    assert sm.REGISTRY["SOPAC"].needs_auth
    assert not sm.REGISTRY["BKG"].needs_auth
    assert not sm.REGISTRY["IGN"].needs_auth


def test_provider_specific_credentials_are_isolated_and_session_only():
    cid1, cid2 = f"test-{uuid.uuid4().hex}", f"test-{uuid.uuid4().hex}"
    dfx.set_provider_credentials("EARTHSCOPE", credential_id=cid1, token="token-one")
    try:
        with dfx._session(provider="EARTHSCOPE", credential_id=cid1) as sess:
            assert sess.headers["Authorization"] == "Bearer token-one"
        with dfx._session(provider="EARTHSCOPE", credential_id=cid2) as sess:
            assert "Authorization" not in sess.headers
    finally:
        dfx.set_provider_credentials("EARTHSCOPE", credential_id=cid1)


def test_cddis_and_sopac_require_their_expected_login_fields():
    cid = f"test-{uuid.uuid4().hex}"
    for provider in ("CDDIS", "SOPAC"):
        try:
            dfx._session(provider=provider, credential_id=cid)
        except dfx.FetchError as exc:
            assert "requires" in str(exc).lower()
        else:
            raise AssertionError(f"{provider} should reject missing credentials")
    dfx.set_provider_credentials("CDDIS", credential_id=cid, username="earthdata-user", password="secret")
    dfx.set_provider_credentials("SOPAC", credential_id=cid, email="devs-test@example.org")
    try:
        with dfx._session(provider="CDDIS", credential_id=cid) as sess:
            assert sess.auth == ("earthdata-user", "secret")
        with dfx._session(provider="SOPAC", credential_id=cid) as sess:
            assert sess.auth == ("anonymous", "devs-test@example.org")
    finally:
        dfx.set_provider_credentials("CDDIS", credential_id=cid)
        dfx.set_provider_credentials("SOPAC", credential_id=cid)
