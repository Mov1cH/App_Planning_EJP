"""Images à copier : planning du mois en PNG, boutons « Copier l'image »."""
import io

from PIL import Image

from tests.test_securite import ORIGINE, _connexion, _site


def test_planning_en_png_et_boutons_copier(tmp_path):
    c, S, eid = _site(tmp_path)
    try:
        assert _connexion(c).status_code == 303
        c.post("/generer_planning", headers=ORIGINE, data={"annee": 2026, "mois": 12})
        img = c.get("/planning/exporter/image?annee=2026&mois=12")
        assert img.status_code == 200 and img.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(img.content)).size[0] > 1000
        for url in ("/evenements?annee=2026&mois=12", "/deroule"):
            assert "Copier l'image" in c.get(url).text, url
    finally:
        c.close()
