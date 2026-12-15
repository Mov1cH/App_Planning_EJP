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
