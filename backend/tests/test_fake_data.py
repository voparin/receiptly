"""
Synthetic receipts (lidl.fake_data) and the fake Lidl Plus API (lidl.fake_lidl).

Agents, CI and screenshot tests use these instead of real purchase data, so they
must be deterministic, realistic enough to exercise every stats query, and
round-trip through the real client and parser.
"""
from pathlib import Path

import pytest

from lidl import db, fake_data
from lidl.client import _parse_html_items, _parse_receipt


@pytest.fixture(scope="module")
def receipts():
    return fake_data.generate(seed=7, start="2022-01-01", end="2024-12-31")


# ── generator ─────────────────────────────────────────────────────────────────

class TestGenerator:
    def test_deterministic_for_same_seed(self, receipts):
        assert fake_data.generate(seed=7, start="2022-01-01", end="2024-12-31") == receipts

    def test_different_seed_differs(self, receipts):
        assert fake_data.generate(seed=8, start="2022-01-01", end="2024-12-31") != receipts

    def test_volume_and_range(self, receipts):
        assert 200 <= len(receipts) <= 600  # ~2-3 shops a week over 3 years
        dates = sorted(r["date"] for r, _ in receipts)
        assert dates[0] >= "2022-01-01" and dates[-1] <= "2024-12-31T23:59:59"

    def test_ids_are_unique_and_obviously_fake(self, receipts):
        ids = [r["id"] for r, _ in receipts]
        assert len(ids) == len(set(ids))
        assert all(i.startswith("FAKE") for i in ids)

    def test_totals_match_items(self, receipts):
        for r, items in receipts:
            assert r["total"] == pytest.approx(sum(i["amount"] - i["discount"] for i in items))
            assert items, "every receipt has items"

    def test_amounts_are_whole_forints(self, receipts):
        for _, items in receipts:
            for i in items:
                assert i["amount"] == int(i["amount"])

    def test_prices_inflate_over_time(self, receipts):
        def avg_price(year):
            ps = [i["unit_price"] for r, items in receipts if r["date"].startswith(year)
                  for i in items if i["name"] == "TEJ 2,8% 1L"]
            return sum(ps) / len(ps)
        assert avg_price("2024") > avg_price("2022") * 1.05

    def test_name_variants_exist(self, receipts):
        names = {i["name"] for _, items in receipts for i in items}
        assert {"NOSZTALGIA KIFLI", "NOSZTALG. KIFLI"} <= names

    def test_has_accented_names_and_kg_items(self, receipts):
        items = [i for _, its in receipts for i in its]
        assert any("Á" in i["name"] or "É" in i["name"] for i in items)
        assert any(i["quantity"] != int(i["quantity"]) for i in items)

    def test_paired_items_are_bought_together(self, receipts):
        with_pasta = [{i["name"] for i in items} for _, items in receipts
                      if any(i["name"] == "SPAGETTI 500G" for i in items)]
        assert len(with_pasta) >= 10
        with_sauce = sum("PARADICSOMSZÓSZ 400G" in names for names in with_pasta)
        assert with_sauce / len(with_pasta) >= 0.7

    def test_some_discounts(self, receipts):
        assert any(i["discount"] > 0 for _, its in receipts for i in its)


@pytest.fixture(scope="module")
def seeded_path(tmp_path_factory, receipts):
    p = str(tmp_path_factory.mktemp("fake") / "fake.db")
    fake_data.seed_db(p, receipts)
    return p


class TestSeededDbFeedsEveryStat:
    @pytest.fixture
    def path(self, seeded_path):
        return seeded_path

    def test_counts(self, path, receipts):
        assert db.receipt_count(path) == len(receipts)

    def test_every_stat_has_data(self, path):
        assert len(db.monthly_spend(path)) >= 30
        assert len(db.spend_by_weekday(path)) == 7
        assert len(db.spend_by_store(path)) >= 3
        assert len(db.yoy_spend(path)) == 3
        assert db.basket_pairs(min_support=5, path=path)
        assert db.price_history("BANÁN", path)
        assert db.price_anomalies(path=path)
        basket = db.smart_basket_inflation(path=path)
        assert basket["basket"]


# ── Lidl payload rendering ────────────────────────────────────────────────────

class TestPayloadRoundTrip:
    def test_html_round_trips_through_real_parser(self, receipts):
        for r, items in receipts[:50]:
            payload = fake_data.to_api_detail(r, items, fmt="html")
            parsed = _parse_html_items(payload["htmlPrintedReceipt"])
            assert [p["name"] for p in parsed] == [i["name"] for i in items]
            for p, i in zip(parsed, items, strict=True):
                assert p["quantity"] == pytest.approx(i["quantity"])
                assert p["unit_price"] == pytest.approx(i["unit_price"])
                assert p["amount"] == pytest.approx(i["amount"])

    def test_json_round_trips_including_discounts(self, receipts):
        for r, items in receipts[:50]:
            receipt, parsed = _parse_receipt(fake_data.to_api_detail(r, items, fmt="json"))
            assert receipt["id"] == r["id"] and receipt["total"] == pytest.approx(r["total"])
            assert [(p["name"], p["amount"], p["discount"]) for p in parsed] == \
                   [(i["name"], i["amount"], i["discount"]) for i in items]


# ── fake Lidl API + real client, end to end ───────────────────────────────────

class TestEndToEndSync:
    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        # Skip the client's polite inter-request delays. Stub only lidl.client's `time`
        # reference — patching time.sleep itself would change it process-wide.
        import types
        monkeypatch.setattr("lidl.client.time", types.SimpleNamespace(sleep=lambda s: None))
        env_file = tmp_path / ".env"
        env_file.write_text("LIDL_REFRESH_TOKEN=fake-refresh-0\n")
        monkeypatch.setenv("LIDL_ENV_FILE", str(env_file))
        monkeypatch.setenv("LIDL_COUNTRY", "HU")
        return tmp_path

    def _serve(self, monkeypatch, receipts, **kw):
        from lidl import fake_lidl
        server = fake_lidl.serve_in_thread(fake_lidl.create_app(receipts, **kw))
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", server.base_url)
        monkeypatch.setenv("LIDL_TICKETS_BASE", server.base_url + "/api")
        return server

    @pytest.mark.parametrize("fmt", ["html", "json"])
    def test_full_sync_then_incremental(self, env, monkeypatch, fmt):
        from lidl import client
        small = fake_data.generate(seed=3, start="2024-01-01", end="2024-03-31")
        server = self._serve(monkeypatch, small, fmt=fmt, page_size=7)
        try:
            path = str(env / "e2e.db")
            new, total, skipped = client.sync_all(path=path)
            assert (new, total, skipped) == (len(small), len(small), 0)
            r, items = db.get_receipt(small[0][0]["id"], path)
            assert [i["name"] for i in items] == [i["name"] for i in small[0][1]]
            assert client.sync_all(path=path) == (0, len(small), len(small))
        finally:
            server.stop()

    def test_token_refresh_is_persisted(self, env, monkeypatch):
        from lidl import client
        server = self._serve(monkeypatch, fake_data.generate(seed=3, start="2024-01-01", end="2024-01-31"))
        try:
            client.sync_all(path=str(env / "t.db"))
            assert "LIDL_ACCESS_TOKEN" in (env / ".env").read_text()
        finally:
            server.stop()

    def test_failed_receipts_are_reported(self, env, monkeypatch):
        from lidl import client
        small = fake_data.generate(seed=3, start="2024-01-01", end="2024-02-29")
        bad = small[1][0]["id"]
        server = self._serve(monkeypatch, small, fail_ids={bad})
        try:
            errors = []
            new, total, _ = client.sync_all(path=str(env / "f.db"), errors=errors)
            assert new == total - 1 and [e[0] for e in errors] == [bad]
        finally:
            server.stop()

    def test_rejects_wrong_token(self, env, monkeypatch):
        import httpx
        server = self._serve(monkeypatch, [])
        try:
            r = httpx.get(server.base_url + "/api/v2/HU/tickets",
                          headers={"Authorization": "Bearer nope"})
            assert r.status_code == 401
        finally:
            server.stop()


class TestEndpointOverridesAreLocalOnly:
    @pytest.mark.parametrize("var", ["LIDL_ACCOUNTS_BASE", "LIDL_TICKETS_BASE"])
    def test_non_local_override_is_refused(self, monkeypatch, var):
        from lidl import auth, client
        monkeypatch.setenv(var, "https://evil.example.com")
        with pytest.raises(RuntimeError, match="localhost"):
            auth._token_url() if var == "LIDL_ACCOUNTS_BASE" else client._tickets_base()

    def test_defaults_are_real_lidl(self, monkeypatch):
        from lidl import auth, client
        monkeypatch.delenv("LIDL_ACCOUNTS_BASE", raising=False)
        monkeypatch.delenv("LIDL_TICKETS_BASE", raising=False)
        assert auth._token_url() == "https://accounts.lidl.com/connect/token"
        assert client._tickets_base() == "https://tickets.lidlplus.com/api"


# ── CLI: lidl seed-fake ───────────────────────────────────────────────────────

class TestSeedFakeCli:
    def _run(self, *args):
        from click.testing import CliRunner
        from cli import cli
        return CliRunner().invoke(cli, ["seed-fake", *args])

    def test_creates_db(self, tmp_path):
        path = tmp_path / "f.db"
        r = self._run("--path", str(path), "--start", "2024-01-01")
        assert r.exit_code == 0, r.output
        assert db.receipt_count(str(path)) > 0

    def test_refuses_existing_file_without_force(self, tmp_path):
        path = tmp_path / "f.db"
        self._run("--path", str(path), "--start", "2024-06-01")
        r = self._run("--path", str(path), "--start", "2024-06-01")
        assert r.exit_code != 0 and "--force" in r.output

    def test_force_replaces_fake_db(self, tmp_path):
        path = tmp_path / "f.db"
        self._run("--path", str(path), "--start", "2024-06-01", "--seed", "1")
        r = self._run("--path", str(path), "--start", "2024-11-01", "--seed", "2", "--force")
        assert r.exit_code == 0, r.output
        dates = [x["date"] for x in db.list_receipts(size=1000, path=str(path))[0]]
        assert min(dates) >= "2024-11-01"

    def test_never_touches_a_db_with_real_receipts(self, tmp_path):
        path = str(tmp_path / "real.db")
        db.init(path)
        db.upsert_receipt({"id": "123456789", "date": "2024-01-01T10:00:00", "store_name": "x",
                           "store_address": "", "total": 1.0, "currency": "HUF"}, [], path)
        r = self._run("--path", path, "--force")
        assert r.exit_code != 0 and "real" in r.output.lower()
        assert db.receipt_count(path) == 1


# ── review fixes: fake mode can never touch real credentials or real data ─────

class TestFakeModeGuards:
    @pytest.fixture
    def real_home(self, tmp_path, monkeypatch):
        """A cwd holding a 'real' .env and lidl.db, like backend/ on the user's machine."""
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".env").write_text("LIDL_REFRESH_TOKEN=REAL-REFRESH\n")
        for var in ("LIDL_ENV_FILE", "LIDL_DB_PATH", "LIDL_ACCOUNTS_BASE", "LIDL_TICKETS_BASE"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("LIDL_COUNTRY", "HU")
        return tmp_path

    def test_one_override_alone_is_refused(self, real_home, monkeypatch):
        from lidl import client
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        monkeypatch.setenv("LIDL_ENV_FILE", str(real_home / "throwaway.env"))
        with pytest.raises(RuntimeError, match="both"):
            client._tickets_base()

    def test_fake_mode_requires_explicit_env_file(self, real_home, monkeypatch):
        from lidl import auth
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        with pytest.raises(RuntimeError, match="LIDL_ENV_FILE"):
            auth._token_url()

    def test_fake_mode_refuses_the_default_env_file(self, real_home, monkeypatch):
        from lidl import auth
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        monkeypatch.setenv("LIDL_ENV_FILE", "./.env")
        with pytest.raises(RuntimeError, match="LIDL_ENV_FILE"):
            auth._token_url()

    def test_real_tokens_survive_a_misconfigured_fake_sync(self, real_home, monkeypatch):
        from lidl import client, fake_lidl
        server = fake_lidl.serve_in_thread(fake_lidl.create_app(
            fake_data.generate(seed=3, start="2024-01-01", end="2024-01-31")))
        try:
            monkeypatch.setenv("LIDL_ACCOUNTS_BASE", server.base_url)
            monkeypatch.setenv("LIDL_TICKETS_BASE", server.base_url + "/api")
            with pytest.raises(RuntimeError):
                client.sync_all(path=str(real_home / "x.db"))
        finally:
            server.stop()
        assert (real_home / ".env").read_text() == "LIDL_REFRESH_TOKEN=REAL-REFRESH\n"

    def test_fake_sync_refuses_a_db_with_real_receipts(self, real_home, monkeypatch):
        from lidl import client
        real_db = str(real_home / "lidl.db")
        db.init(real_db)
        db.upsert_receipt({"id": "123456789", "date": "2024-01-01T10:00:00", "store_name": "x",
                           "store_address": "", "total": 1.0, "currency": "HUF"}, [], real_db)
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        monkeypatch.setenv("LIDL_ENV_FILE", str(real_home / "throwaway.env"))
        with pytest.raises(RuntimeError, match=r"Refusing .*\(real DB\)"):
            client.sync_all(path=real_db)
        assert db.receipt_count(real_db) == 1

    def test_no_override_means_no_fake_mode_checks(self, real_home):
        from lidl import auth, client
        assert auth._token_url().startswith("https://accounts.lidl.com")
        assert client._tickets_base().startswith("https://tickets.lidlplus.com")


class TestSeedFakeSafety:
    def _run(self, *args):
        from click.testing import CliRunner
        from cli import cli
        return CliRunner().invoke(cli, ["seed-fake", *args])

    def test_force_never_deletes_a_non_receipts_sqlite_file(self, tmp_path):
        import sqlite3
        other = tmp_path / "notes.sqlite"
        con = sqlite3.connect(other)
        con.execute("CREATE TABLE notes (t TEXT)")
        con.execute("INSERT INTO notes VALUES ('keep me')")
        con.commit(); con.close()
        r = self._run("--path", str(other), "--force")
        assert r.exit_code != 0
        assert sqlite3.connect(other).execute("SELECT t FROM notes").fetchone()[0] == "keep me"

    def test_force_never_deletes_a_non_sqlite_file(self, tmp_path):
        f = tmp_path / "important.txt"
        f.write_text("data")
        r = self._run("--path", str(f), "--force")
        assert r.exit_code != 0 and f.read_text() == "data"

    def test_empty_file_may_be_replaced(self, tmp_path):
        f = tmp_path / "f.db"
        f.touch()
        r = self._run("--path", str(f), "--start", "2024-11-01")
        assert r.exit_code == 0, r.output
        assert db.receipt_count(str(f)) > 0

    def test_force_clears_stale_wal_and_shm(self, tmp_path):
        path = tmp_path / "f.db"
        self._run("--path", str(path), "--start", "2024-11-01", "--seed", "1")
        for suffix in ("-wal", "-shm"):
            (tmp_path / f"f.db{suffix}").write_bytes(b"STALE" * 100)
        r = self._run("--path", str(path), "--start", "2024-12-01", "--seed", "2", "--force")
        assert r.exit_code == 0, r.output
        for suffix in ("-wal", "-shm"):
            p = tmp_path / f"f.db{suffix}"
            assert not p.exists() or b"STALE" not in p.read_bytes()
        assert db.receipt_count(str(path)) > 0


# ── second review: content-based checks, fail closed ──────────────────────────

class TestFakeModeContentChecks:
    @pytest.fixture
    def fake_env(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        return tmp_path

    @pytest.mark.parametrize("content", [
        "LIDL_REFRESH_TOKEN=REAL-REFRESH\n",
        "LIDL_REFRESH_TOKEN=fake-ok\nLIDL_ACCESS_TOKEN=eyJreal.access.token\n",
    ])
    def test_env_file_holding_a_real_token_is_refused_wherever_it_lives(self, fake_env, monkeypatch, content):
        from lidl import auth
        elsewhere = fake_env / "sub" / "copy-of-real.env"
        elsewhere.parent.mkdir()
        elsewhere.write_text(content)
        monkeypatch.setenv("LIDL_ENV_FILE", str(elsewhere))
        with pytest.raises(RuntimeError, match="real"):
            auth._token_url()
        assert elsewhere.read_text() == content

    def test_symlink_to_real_env_is_refused(self, fake_env, monkeypatch):
        from lidl import auth
        real = fake_env / "real.env"
        real.write_text("LIDL_REFRESH_TOKEN=REAL\n")
        link = fake_env / "innocent.env"
        link.symlink_to(real)
        monkeypatch.setenv("LIDL_ENV_FILE", str(link))
        with pytest.raises(RuntimeError, match="real"):
            auth._token_url()

    @pytest.mark.parametrize("content", ["", "LIDL_REFRESH_TOKEN=fake-start\n",
                                         "LIDL_REFRESH_TOKEN=fake-refresh-1\nLIDL_ACCESS_TOKEN=fake-access-2\n"])
    def test_fake_or_empty_env_file_is_accepted(self, fake_env, monkeypatch, content):
        from lidl import auth
        f = fake_env / "fake.env"
        f.write_text(content)
        monkeypatch.setenv("LIDL_ENV_FILE", str(f))
        assert auth._token_url() == "http://127.0.0.1:9/connect/token"

    def test_login_is_refused_in_fake_mode(self, fake_env, monkeypatch):
        from lidl import auth
        f = fake_env / "fake.env"
        f.write_text("LIDL_REFRESH_TOKEN=fake-start\n")
        monkeypatch.setenv("LIDL_ENV_FILE", str(f))
        with pytest.raises(RuntimeError, match="fake mode"):
            auth.login_interactive()


class TestClassifyDbFailsClosed:
    def test_initialised_db_without_receipts_is_initialised(self, tmp_path):
        path = str(tmp_path / "new.db")
        db.init(path)
        assert db.classify_db(path) == "initialised"

    def test_path_with_uri_special_characters(self, tmp_path):
        d = tmp_path / "odd#dir?x%20"
        d.mkdir()
        path = str(d / "lidl.db")
        db.init(path)
        db.upsert_receipt({"id": "999", "date": "2024-01-01T10:00:00", "store_name": "x",
                           "store_address": "", "total": 1.0, "currency": "HUF"}, [], path)
        assert db.classify_db(path) == "real"

    def test_zero_byte_file_with_data_in_wal_is_not_empty(self, tmp_path):
        import sqlite3
        path = tmp_path / "lidl.db"
        con = sqlite3.connect(path)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE receipts (id TEXT)")
        con.execute("INSERT INTO receipts VALUES ('999')")
        con.commit()          # connection stays open: data lives in lidl.db-wal
        try:
            assert (tmp_path / "lidl.db-wal").stat().st_size > 0
            if path.stat().st_size == 0:
                assert db.classify_db(str(path)) != "empty"
        finally:
            con.close()

    def test_unreadable_db_is_unknown(self, tmp_path, monkeypatch):
        import sqlite3
        path = tmp_path / "lidl.db"
        db.init(str(path))

        def boom(*a, **k):
            raise sqlite3.OperationalError("database is locked")
        monkeypatch.setattr("lidl.db.sqlite3.connect", boom)
        assert db.classify_db(str(path)) == "unknown"

    def test_fake_sync_refuses_unknown_db(self, tmp_path, monkeypatch):
        from lidl import client
        f = tmp_path / "fake.env"
        f.write_text("LIDL_REFRESH_TOKEN=fake-start\n")
        monkeypatch.setenv("LIDL_ENV_FILE", str(f))
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        monkeypatch.setattr("lidl.db.classify_db", lambda p: "unknown")
        with pytest.raises(RuntimeError, match="Refusing"):
            client.sync_all(path=str(tmp_path / "x.db"))

    def test_real_sync_refuses_a_fake_db(self, tmp_path, monkeypatch):
        from lidl import client
        for var in ("LIDL_ACCOUNTS_BASE", "LIDL_TICKETS_BASE"):
            monkeypatch.delenv(var, raising=False)
        path = str(tmp_path / "fake.db")
        fake_data.seed_db(path, fake_data.generate(seed=1, start="2024-12-01", end="2024-12-10"))
        with pytest.raises(RuntimeError, match="fake"):
            client.sync_all(path=path)


# ── third review ──────────────────────────────────────────────────────────────

class TestInitialisedDbIsProtected:
    def test_seed_fake_needs_force_for_initialised_db(self, tmp_path):
        from click.testing import CliRunner
        from cli import cli
        path = str(tmp_path / "lidl.db")
        db.init(path)
        r = CliRunner().invoke(cli, ["seed-fake", "--path", path, "--start", "2024-12-01"])
        assert r.exit_code != 0 and "--force" in r.output
        assert db.classify_db(path) == "initialised"

    def test_fake_sync_refuses_initialised_db(self, tmp_path, monkeypatch):
        from lidl import client
        path = str(tmp_path / "lidl.db")
        db.init(path)
        f = tmp_path / "fake.env"
        f.write_text("LIDL_REFRESH_TOKEN=fake-start\n")
        monkeypatch.setenv("LIDL_ENV_FILE", str(f))
        monkeypatch.setenv("LIDL_ACCOUNTS_BASE", "http://127.0.0.1:9")
        monkeypatch.setenv("LIDL_TICKETS_BASE", "http://127.0.0.1:9/api")
        with pytest.raises(RuntimeError, match="initialised"):
            client.sync_all(path=path)

    def test_real_sync_accepts_initialised_db(self, tmp_path, monkeypatch):
        import httpx
        import respx
        from lidl import client
        path = str(tmp_path / "lidl.db")
        db.init(path)
        monkeypatch.setattr("lidl.client.get_access_token", lambda: "t")
        monkeypatch.setenv("LIDL_COUNTRY", "HU")
        with respx.mock:
            respx.get("https://tickets.lidlplus.com/api/v2/HU/tickets").mock(
                return_value=httpx.Response(200, json={"tickets": [], "totalCount": 0}))
            assert client.sync_all(path=path) == (0, 0, 0)


class TestEnvFilePathIsTheSameOneChecked:
    def test_whitespace_around_env_file_path(self, tmp_path, monkeypatch):
        from lidl import auth
        (tmp_path / "fake.env").write_text("LIDL_REFRESH_TOKEN=fake-start\n")
        monkeypatch.setenv("LIDL_ENV_FILE", f"  {tmp_path / 'fake.env'}  ")
        assert auth._env_path() == tmp_path / "fake.env"


class TestHermeticSafetyNet:
    def test_db_path_is_a_throwaway(self):
        import os
        p = os.environ.get("LIDL_DB_PATH", "")
        assert p and Path(p).name != "lidl.db" or "pytest" in p

    def test_real_credentials_are_not_in_the_environment(self):
        import os
        for var in ("LIDL_REFRESH_TOKEN", "LIDL_ACCESS_TOKEN", "LIDL_PASSWORD", "LIDL_PHONE",
                    "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
            assert not os.environ.get(var), var

    def test_dns_lookups_are_refused(self):
        import socket
        with pytest.raises(RuntimeError, match="network"):
            socket.getaddrinfo("accounts.lidl.com", 443)

    def test_connect_ex_is_refused(self):
        import socket
        s = socket.socket()
        try:
            with pytest.raises(RuntimeError, match="network"):
                s.connect_ex(("93.184.216.34", 80))
        finally:
            s.close()

    def test_localhost_still_works(self):
        import socket
        assert socket.getaddrinfo("127.0.0.1", 80)
