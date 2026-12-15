"""Calendrier des événements et export JPG du mois."""
import io
from datetime import date

from PIL import Image

import main
from app import exports, models, services
from tests.test_securite import ORIGINE, _connexion, _site


def test_calendrier_evenements_et_image(tmp_path):
    c, S, eid = _site(tmp_path)
    try:
        assert _connexion(c).status_code == 303
        assert c.get("/evenements?annee=2026&mois=12").status_code == 200

        r = c.post("/evenements", headers=ORIGINE, follow_redirects=False,
                   data={"titre": "Soirée de louange", "jour": "2026-12-19", "heure": "19:30", "lieu": "Salle B"})
        assert r.status_code == 303 and r.headers["location"] == "/evenements?annee=2026&mois=12"
        c.post("/evenements", headers=ORIGINE, data={"titre": "Retraite", "jour": "2026-12-30", "jour_fin": "2027-01-02"})
        c.post("/evenements", headers=ORIGINE, data={"titre": "", "jour": "2026-12-01"})  # refusé : pas de titre
        c.post("/evenements", headers=ORIGINE, data={"titre": "X", "jour": "2026-12-10", "jour_fin": "2026-12-01"})  # fin avant début

        db = S()
        assert db.query(models.Evenement).count() == 2
        db.add(models.CulteUnique(eglise_id=eid, date=date(2026, 12, 27))); db.commit()

        cal = services.calendrier_mois(db, eid, 2026, 12)
        assert [i.titre for i in cal.items] == ["Soirée de louange", "Culte unique ICC x EJP", "Retraite"]
        assert cal.du_jour(date(2026, 12, 31))[0].titre == "Retraite"
        assert [i.titre for i in services.calendrier_mois(db, eid, 2027, 1).items] == ["Retraite"]
        assert services.heure_fr("19:30") == "19h30" and services.heure_fr("10:00") == "10h"

        page = c.get("/evenements?annee=2026&mois=12").text
        assert "Soirée de louange" in page and "19h30" in page and "Culte unique ICC x EJP" in page

        img = c.get("/evenements/export.jpg?annee=2026&mois=12")
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert "evenements_12_2026.jpg" in img.headers["content-disposition"]
        assert Image.open(io.BytesIO(img.content)).size[0] == 1080

        evt = db.query(models.Evenement).filter_by(titre="Soirée de louange").one()
        assert "Modifier l&#39;événement" in c.get(f"/evenements?annee=2026&mois=12&modifier={evt.id}").text
        c.post(f"/evenements/{evt.id}/modifier", headers=ORIGINE,
               data={"titre": "Louange", "jour": "2026-12-20", "heure": ""})
        db.expire_all()
        assert (evt.titre, evt.date, evt.heure) == ("Louange", date(2026, 12, 20), None)
        c.post(f"/evenements/{evt.id}/supprimer", headers=ORIGINE)
        assert db.query(models.Evenement).count() == 1
    finally:
        main.app.dependency_overrides.clear()


def test_image_calendrier_beaucoup_d_evenements():
    items = [services.ItemCalendrier(date(2026, 3, j), date(2026, 3, j), f"Événement au titre assez long numéro {j}",
                                     "18:00", "Une salle quelque part en ville") for j in range(1, 21)]
    cal = services.CalendrierMois(2026, 3, __import__("calendar").Calendar(0).monthdatescalendar(2026, 3), items)
    jpg = exports.image_calendrier("Église test", {"acc": "#1F4D3A", "light": "#BFD6C9"}, "ejp", cal)
    w, h = Image.open(io.BytesIO(jpg)).size
    assert w == 1080 and h > 1350


def test_evenements_repetes(tmp_path):
    c, S, eid = _site(tmp_path)
    try:
        _connexion(c)
        c.post("/evenements", headers=ORIGINE, data={"titre": "Prière", "jour": "2026-12-28", "heure": "19:00",
                                                    "repetition": "mois_dernier"})
        c.post("/evenements", headers=ORIGINE, data={"titre": "Répétition", "jour": "2026-12-08",
                                                    "repetition": "mois_rang", "repete_jusqu": "2027-02-28"})
        c.post("/evenements", headers=ORIGINE, data={"titre": "Jeunes", "jour": "2026-12-04", "repetition": "semaine"})
        db = S()

        def dates(a, m, titre):
            return [i.debut.day for i in services.calendrier_mois(db, eid, a, m).items if i.titre == titre]
        assert dates(2026, 11, "Prière") == []
        assert dates(2026, 12, "Prière") == [28]
        assert dates(2027, 3, "Prière") == [29]
        assert dates(2027, 1, "Répétition") == [12] and dates(2027, 3, "Répétition") == []
        assert dates(2026, 12, "Jeunes") == [4, 11, 18, 25] and dates(2027, 1, "Jeunes") == [1, 8, 15, 22, 29]
        it = [i for i in services.calendrier_mois(db, eid, 2027, 1).items if i.titre == "Prière"][0]
        assert it.repetition == "Le dernier lundi de chaque mois"
        assert services.libelle_repetition("mois_rang", date(2026, 12, 8)) == "Le 2e mardi de chaque mois"
        page = c.get("/evenements?annee=2027&mois=1").text
        assert "Le dernier lundi de chaque mois" in page
        assert c.get("/evenements/export.jpg?annee=2027&mois=1").status_code == 200
    finally:
        main.app.dependency_overrides.clear()


def test_repetition_tous_les_x_mois():
    r = services.occurrences
    tous = [j for m in range(1, 13) for j in r("mois_dernier", date(2026, 12, 28), date(2027, m, 1),
                                                    date(2027, m, 28) if m == 2 else date(2027, m, 30) if m in (4, 6, 9, 11) else date(2027, m, 31),
                                                    None, 3)]
    assert [j.month for j in tous] == [3, 6, 9, 12]
    assert r("semaine", date(2026, 12, 4), date(2026, 12, 1), date(2026, 12, 31), None, 2) == [date(2026, 12, 4), date(2026, 12, 18)]
    assert services.libelle_repetition("mois_dernier", date(2026, 12, 28), 3) == "Le dernier lundi du mois, tous les 3 mois"


def test_supprimer_une_date_ou_les_suivantes(tmp_path):
    c, S, eid = _site(tmp_path)
    try:
        _connexion(c)
        c.post("/evenements", headers=ORIGINE, data={"titre": "Jeunes", "jour": "2026-12-04", "repetition": "semaine"})
        db = S()
        evt = db.query(models.Evenement).one()

        def jours(a=2026, m=12):
            return [i.debut.day for i in services.calendrier_mois(db, eid, a, m).items]
        c.post(f"/evenements/{evt.id}/supprimer", headers=ORIGINE, data={"portee": "date", "jour": "2026-12-11"})
        db.expire_all()
        assert jours() == [4, 18, 25]
        c.post(f"/evenements/{evt.id}/supprimer", headers=ORIGINE, data={"portee": "suivantes", "jour": "2026-12-25"})
        db.expire_all()
        assert jours() == [4, 18] and jours(2027, 1) == []
        assert 'data-suppr-serie' in c.get("/evenements?annee=2026&mois=12").text
        c.post(f"/evenements/{evt.id}/supprimer", headers=ORIGINE, data={"portee": "tout", "jour": "2026-12-18"})
        assert db.query(models.Evenement).count() == 0
    finally:
        main.app.dependency_overrides.clear()
