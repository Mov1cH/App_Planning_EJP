"""Correctifs de l'audit de sécurité du 28/11/2026."""
import os

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from app import exports, models
from app.security import hash_password

ORIGINE = {"Origin": "http://testserver"}


def _site(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/s.db")
    models.Base.metadata.create_all(bind=eng)
    S = sessionmaker(bind=eng)
    db = S()
    eg = models.Eglise(nom_eglise="A", email="a@test.fr", mot_de_passe_hash=hash_password("motdepasse1"), is_verified=True)
    db.add(eg); db.commit()
    main.app.dependency_overrides[main.get_db] = lambda: S()
    return TestClient(main.app), S, eg.id


def _connexion(c, mdp="motdepasse1"):
    return c.post("/login", data={"email": "a@test.fr", "mot_de_passe": mdp}, headers=ORIGINE, follow_redirects=False)


def test_post_sans_origine_refuse_sauf_webhook(tmp_path):
    c, _, _ = _site(tmp_path)
    try:
        assert c.post("/login", data={"email": "x", "mot_de_passe": "y"}).status_code == 403
        assert c.post("/api/sheet/modification", json={}).status_code in (401, 503)
        assert c.post("/login", content=b"x" * (4 * 1024 * 1024), headers=ORIGINE).status_code == 413
        assert "default-src 'self'" in c.get("/login").headers["content-security-policy"]
    finally:
        main.app.dependency_overrides.clear()


def test_session_fermee_apres_changement_de_mot_de_passe(tmp_path):
    c, S, eid = _site(tmp_path)
    try:
        assert _connexion(c).status_code == 303
        vole = dict(c.cookies)  # cookie copié par un tiers
        c2 = TestClient(main.app); c2.cookies.update(vole)
        assert c2.get("/", follow_redirects=False).status_code == 200
        r = c.post("/profil/mot-de-passe", headers=ORIGINE, follow_redirects=False,
                   data={"mot_de_passe_actuel": "motdepasse1", "nouveau_mot_de_passe": "nouveau-mdp-2",
                         "confirmation_mot_de_passe": "nouveau-mdp-2"})
        assert r.status_code == 303
        assert c.get("/", follow_redirects=False).status_code == 200  # cet appareil reste connecté
        assert c2.get("/", follow_redirects=False).headers.get("location") == "/login"  # l'autre est déconnecté
    finally:
        main.app.dependency_overrides.clear()


def test_dates_absurdes_sans_erreur_500(tmp_path):
    c, _, _ = _site(tmp_path)
    try:
        _connexion(c)
        for d in ("9999-12-31", "0001-01-01", "abc"):
            assert c.get(f"/stats/culte?date_str={d}").status_code < 500
            assert c.get(f"/deroule?date_str={d}").status_code < 500
    finally:
        main.app.dependency_overrides.clear()


def test_ip_non_falsifiable_hors_vercel(tmp_path):
    c, _, _ = _site(tmp_path)
    try:
        codes = [c.post("/login", data={"email": "a@test.fr", "mot_de_passe": "faux"},
                        headers={**ORIGINE, "X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(12)]
        assert 429 in codes
    finally:
        main.app.dependency_overrides.clear()
        main.login_limiter.reset("testclient")


def test_csv_neutralise_les_formules():
    assert exports._cellule_sure("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert exports._cellule_sure("Marie") == "Marie"


def test_synchro_reservee_a_l_eglise_du_sheet(monkeypatch):
    monkeypatch.setenv("SHEET_EGLISE_ID", "1")
    monkeypatch.setattr(main.sheets_sync, "client_depuis_env", lambda: object())
    assert main._client_sheet(models.Eglise(id=2)) is None
    assert main._client_sheet(models.Eglise(id=1)) is not None
    monkeypatch.delenv("SHEET_EGLISE_ID")
    assert main._client_sheet(models.Eglise(id=1)) is None
