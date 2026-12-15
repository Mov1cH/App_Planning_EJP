"""Exports PDF et CSV (Excel) du planning mensuel."""
import csv
import io
import re
import unicodedata
from typing import Optional


from .config import BASE_DIR
from .services import MOIS_FR, PlanningMois

ASSETS = BASE_DIR / "app" / "pdf_assets"
ASSETS_FONTS = BASE_DIR / "app" / "fonts"


def _latin1(texte: str) -> str:
    """Les polices PDF intégrées ne gèrent que le latin-1 : on remplace le reste proprement."""
    remplacements = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "œ": "oe", "Œ": "OE"}
    for a, b in remplacements.items():
        texte = texte.replace(a, b)
    try:
        texte.encode("latin-1")
        return texte
    except UnicodeEncodeError:
        normalise = unicodedata.normalize("NFKD", texte)
        return normalise.encode("latin-1", "ignore").decode("latin-1")


def nom_fichier(nom_eglise: str, planning: PlanningMois, extension: str) -> str:
    base = unicodedata.normalize("NFKD", nom_eglise).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-zA-Z0-9]+", "_", base).strip("_").lower() or "eglise"
    return f"planning_{base}_{planning.mois:02d}_{planning.annee}.{extension}"


def _hex(c: str):
    from reportlab.lib.colors import HexColor
    return HexColor(c)


_FONTS_OK = False
_FILIGRANES = {}


def _filigrane(fichier: str, couleur_hex: str, force: float = 2):
    """Logo en filigrane teinté de la couleur de l'église (mis en cache)."""
    cle = (fichier, couleur_hex, force)
    if cle not in _FILIGRANES:
        from PIL import Image
        from reportlab.lib.utils import ImageReader
        base = Image.open(ASSETS / fichier).convert("RGBA")
        r, g, b = (int(couleur_hex.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        alpha = base.getchannel("A").point(lambda a: min(255, int(a * force)))
        teinte = Image.new("RGBA", base.size, (r, g, b, 0))
        teinte.putalpha(alpha)
        _FILIGRANES[cle] = ImageReader(teinte)
    return _FILIGRANES[cle]


def _polices() -> None:
    global _FONTS_OK
    if _FONTS_OK:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for nom in ("InterDisplay-ExtraBold", "Inter-Regular", "Inter-SemiBold", "Inter-Bold",
                "DMSans-Regular", "DMSans-Medium", "DMSans-Bold", "ArchivoBlack-Regular"):
        pdfmetrics.registerFont(TTFont(nom, str(ASSETS_FONTS / f"{nom}.ttf")))
    _FONTS_OK = True


def _lignes(texte: str, police: str, taille: float, largeur: float):
    """Découpe un texte en lignes tenant dans la largeur donnée."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    mots, lignes, courante = texte.split(), [], ""
    for mot in mots:
        essai = f"{courante} {mot}".strip()
        if stringWidth(essai, police, taille) <= largeur or not courante:
            courante = essai
        else:
            lignes.append(courante)
            courante = mot
    if courante:
        lignes.append(courante)
    return lignes or [""]


def planning_pdf(nom_eglise: str, planning: PlanningMois, couleur: dict, prochain=None, organisation: str = "ejp") -> bytes:
    """PDF A4 paysage dans le style de l'application : une colonne par dimanche."""
    import io as _io
    from datetime import date as _date
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    _polices()
    W, H = landscape(A4)
    M = 34
    buf = _io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Planning {MOIS_FR[planning.mois]} {planning.annee} - {nom_eglise}")
    c.setAuthor(nom_eglise)

    noir, gris, filet, papier = _hex("#0A0A0A"), _hex("#6B6D73"), _hex("#DCDDD9"), _hex("#F1F1EE")
    acc, acc_clair = _hex(couleur["acc"]), _hex(couleur["light"])
    acc_doux, acc_fonce = _hex(couleur["soft"]), _hex(couleur["ink"])

    # Logo en filigrane, en bas à droite, teinté de la couleur de l'église
    try:
        if organisation == "icc":
            _m = _filigrane("icc-mark-dark.png", couleur["acc"]); _w, _h = _m.getSize()
            c.drawImage(_m, W - 430, -150, width=480, height=480 * _h / _w, mask="auto")
        else:
            _m = _filigrane("mark-dark.png", couleur["acc"])
            c.drawImage(_m, W - 400, -170, width=470, height=470 * 409 / 281, mask="auto")
    except Exception:  # noqa: BLE001
        pass

    # En-tête
    try:
        from reportlab.lib.utils import ImageReader
        logo = ImageReader(str(ASSETS / ("icc-logo.png" if organisation == "icc" else "logo.png")))
        lw, lh = logo.getSize()
        c.drawImage(logo, M, H - M - 40, height=40, width=40 * lw / lh, mask="auto")
    except Exception:  # noqa: BLE001
        pass
    c.setFillColor(gris); c.setFont("Inter-SemiBold", 9.5)
    c.drawRightString(W - M, H - M - 12, nom_eglise)
    c.drawRightString(W - M, H - M - 26, "Planning des cultes")

    titre_y = H - M - 98
    c.setFillColor(noir); c.setFont("InterDisplay-ExtraBold", 56)
    mois = MOIS_FR[planning.mois]
    c.drawString(M - 2, titre_y, mois)
    c.setFillColor(acc)
    c.drawString(M - 2 + stringWidth(mois + " ", "InterDisplay-ExtraBold", 56), titre_y, str(planning.annee))

    total, manquantes = planning.places_totales, planning.places_manquantes
    resume = f"{len(planning.dimanches)} dimanches, {total - manquantes} places pourvues sur {total}"
    if manquantes:
        resume += f", {manquantes} à pourvoir"

    # Colonnes
    n = max(1, len(planning.dimanches))
    gap = 10
    top = titre_y - 24
    bottom = M + 22
    col_w = (W - 2 * M - gap * (n - 1)) / n
    pad = 14
    inner = col_w - 2 * pad
    roles = planning.lignes
    par_jour = planning.par_dimanche()

    # Hauteur de chaque rôle = la plus grande parmi les dimanches (lignes alignées)
    def mesure(echelle):
        haut = []
        for i, ligne in enumerate(roles):
            h_max = 0
            for cell in ligne.cellules:
                nb = sum(len(_lignes(nom, "Inter-Bold", 11.5 * echelle, inner)) for nom in cell.noms) or 1
                h_role = len(_lignes(ligne.role.nom, "Inter-Regular", 8 * echelle, inner))
                h_max = max(h_max, (h_role * 10 + nb * 14.5) * echelle + 14 * echelle)
            haut.append(h_max)
        return haut

    tete = 72
    echelle = 1.45
    hauteurs = mesure(echelle)
    while tete + sum(hauteurs) + 8 > top - bottom and echelle > 0.6:
        echelle -= 0.05
        hauteurs = mesure(echelle)
    col_h = tete + sum(hauteurs) + 8

    for j, d in enumerate(planning.dimanches):
        x = M + j * (col_w + gap)
        y_haut = top
        actif = prochain is not None and d == prochain
        c.saveState()
        if actif:
            c.setFillColor(acc)
        else:
            c.setFillColor(acc_doux); c.setFillAlpha(0.92)
        c.roundRect(x, y_haut - col_h, col_w, col_h, 14, stroke=0, fill=1)
        c.restoreState()

        texte, secondaire, ligne_sep = (_hex("#FFFFFF"), acc_clair, _hex("#FFFFFF")) if actif else (noir, gris, acc_clair)
        c.setFillColor(_hex("#FFFFFF") if actif else acc); c.setFont("InterDisplay-ExtraBold", 40)
        c.drawString(x + pad - 1, y_haut - 46, f"{d.day:02d}")
        c.setFillColor(secondaire); c.setFont("Inter-SemiBold", 8.5)
        c.drawString(x + pad, y_haut - 61, "Prochain culte" if actif else "Dimanche")

        y = y_haut - tete
        if d in planning.uniques:
            c.saveState()
            c.setStrokeColor(ligne_sep); c.setLineWidth(0.6)
            if actif:
                c.setStrokeAlpha(0.3)
            c.line(x + pad, y, x + col_w - pad, y)
            c.restoreState()
            yy = y - 24 * echelle
            c.setFillColor(texte); c.setFont("InterDisplay-ExtraBold", 15 * echelle)
            for l in _lignes(planning.uniques[d], "InterDisplay-ExtraBold", 15 * echelle, inner):
                c.drawString(x + pad, yy, l); yy -= 18 * echelle
            continue
        for i, ligne in enumerate(roles):
            cell = ligne.cellules[j]
            c.saveState()
            c.setStrokeColor(ligne_sep); c.setLineWidth(0.6)
            if actif:
                c.setStrokeAlpha(0.3)
            c.line(x + pad, y, x + col_w - pad, y)
            c.restoreState()
            yy = y - 13 * echelle
            c.setFillColor(secondaire); c.setFont("Inter-Regular", 8 * echelle)
            for l in _lignes(ligne.role.nom, "Inter-Regular", 8 * echelle, inner):
                c.drawString(x + pad, yy, l); yy -= 10 * echelle
            yy -= 4 * echelle
            if cell.noms:
                c.setFillColor(texte); c.setFont("Inter-Bold", 11.5 * echelle)
                for nom in cell.noms:
                    for l in _lignes(nom, "Inter-Bold", 11.5 * echelle, inner):
                        c.drawString(x + pad, yy, l); yy -= 14.5 * echelle
            else:
                label = "À pourvoir"
                lw = stringWidth(label, "Inter-Bold", 8.5) + 14
                c.setFillColor(_hex("#FFFFFF") if actif else acc)
                c.roundRect(x + pad, yy - 4, lw, 14, 7, stroke=0, fill=1)
                c.setFillColor(acc if actif else _hex("#FFFFFF")); c.setFont("Inter-Bold", 8.5)
                c.drawString(x + pad + 7, yy, label)
            y -= hauteurs[i]

    c.setFillColor(gris); c.setFont("Inter-Regular", 8)
    aujourd_hui = _aujourdhui()
    c.drawRightString(W - M, M - 4, resume)
    c.drawString(M, M - 4, f"Édité le {aujourd_hui.day} {MOIS_FR[aujourd_hui.month].lower()} {aujourd_hui.year} avec Planning des cultes")
    c.showPage()
    c.save()
    return buf.getvalue()


def _cellule_sure(valeur: str) -> str:
    """Excel / LibreOffice exécutent une cellule qui commence par = + - @ : on la neutralise avec une apostrophe."""
    return "'" + valeur if valeur[:1] in ("=", "+", "-", "@", "\t", "\r") else valeur


def planning_csv(planning: PlanningMois) -> bytes:
    sortie = io.StringIO()
    writer = csv.writer(sortie, delimiter=";")
    writer.writerow(["Rôle"] + [d.strftime("%d/%m/%Y") for d in planning.dimanches])
    for ligne in planning.lignes:
        writer.writerow([_cellule_sure(ligne.role.nom)]
                        + [planning.uniques[c.date] if c.date in planning.uniques
                           else (_cellule_sure(", ".join(c.noms)) if c.noms else "-") for c in ligne.cellules])
    return sortie.getvalue().encode("utf-8-sig")


def stats_pdf(nom_eglise: str, b, couleur: dict, organisation: str = "ejp") -> bytes:
    """Bilan du suivi des cultes, A4 portrait, organisé comme le « Tableau de Bord Annuel » du Google Sheet :
    bilan (6 chiffres clés), Top 10 des STAR et des services manqués, services prévus et effectués par mois,
    puis une section par mois (chiffres clés, services effectués et manqués), et le détail par culte."""
    import io as _io
    from datetime import date as _date
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    _polices()
    W, H = A4
    M = 36
    buf = _io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Tableau de bord {b.periode.libelle} - {nom_eglise}")
    c.setAuthor(nom_eglise)
    # Couleurs du Sheet
    # Direction « Affiche » : vert profond, menthe, framboise réservée aux services manqués
    sapin, sapin_fonce, clair = _hex("#1D4433"), _hex("#1D4433"), _hex("#B9D3C3")
    vert, terre, label = _hex("#6E9C82"), _hex("#B23A5A"), _hex("#CFE3D6")
    fond, noir, gris, blanc, piste = _hex("#FFFFFF"), _hex("#18201C"), _hex("#69736D"), _hex("#FFFFFF"), _hex("#EEF2EF")
    menthe = label
    page = [1]
    LARG = W - 2 * M
    periode_nom = {"annee": "annuel", "semestre": "du semestre", "trimestre": "du trimestre"}.get(b.periode.type)

    def fond_page():
        c.setFillColor(fond); c.rect(0, 0, W, H, stroke=0, fill=1)

    def pied():
        c.setFillColor(gris); c.setFont("DMSans-Regular", 8)
        j = _aujourdhui()
        c.drawString(M, 20, f"Édité le {j.day} {MOIS_FR[j.month].lower()} {j.year} avec Planning des cultes")
        c.drawRightString(W - M, 20, f"{nom_eglise}, {b.periode.libelle}, page {page[0]}")

    def nouvelle_page():
        pied(); c.showPage(); page[0] += 1; fond_page()
        return H - M

    def place(y, besoin):
        return nouvelle_page() if y - besoin < 40 else y

    HAUTEUR_UTILE = H - M - 40

    def garder_ensemble(y, h):
        """Un bloc qui tient sur une page n'est jamais coupé : s'il ne tient pas ici, il commence page suivante."""
        return place(y, h) if h <= HAUTEUR_UTILE else place(y, min(h, 200))

    def bande(y, texte, besoin=230):
        y = place(y, besoin)  # la bande, ses chiffres clés et le début de ses graphiques restent sur la même page
        c.setFillColor(sapin); c.setFont("ArchivoBlack-Regular", 17)
        c.drawString(M, y - 18, texte)
        c.setStrokeColor(sapin); c.setLineWidth(2); c.line(M, y - 26, W - M, y - 26)
        return y - 38

    def tuiles(y, valeurs, x0=None, largeur=None, h=50):
        """Bande de chiffres clés : (libellé, valeur, alerte[, précision]). La case en alerte passe en framboise."""
        x0 = M if x0 is None else x0
        largeur = LARG if largeur is None else largeur
        tw = largeur / len(valeurs)
        c.setFillColor(menthe); c.rect(x0, y - h, largeur, h, stroke=0, fill=1)
        for i, v in enumerate(valeurs):
            lib, val, alerte = v[0], v[1], v[2]
            sous = v[3] if len(v) > 3 else ""
            x = x0 + i * tw
            if alerte:
                c.setFillColor(terre); c.rect(x, y - h, tw, h, stroke=0, fill=1)
            pad = M if (x0 == 0 and i == 0) else 10
            c.setFillColor(blanc if alerte else sapin); c.setFont("ArchivoBlack-Regular", 19)
            c.drawString(x + pad, y - 25, "–" if val is None else str(val))
            c.setFont("DMSans-Medium", 7.6)
            c.drawString(x + pad, y - 37, nom_coupe(lib, tw - pad - 4, "DMSans-Medium", 7.6))
            if sous:
                c.setFillColor(blanc if alerte else sapin); c.setFont("DMSans-Regular", 6.8)
                c.drawString(x + pad, y - 46, nom_coupe(sous, tw - pad - 4, "DMSans-Regular", 6.8))
        return y - h - 14

    def tuiles_services(y, cp, autres):
        return tuiles(y, [("Services prévus", cp.prevus, False), ("Services assurés", cp.presents, False),
                          ("Services manqués", cp.absences, bool(cp.absences)),
                          ("Taux de présence", f"{cp.taux} %" if cp.taux is not None else None, False)] + autres)

    def nom_coupe(nom, largeur, police="DMSans-Medium", taille=8.5):
        n = nom.strip()
        if stringWidth(n, police, taille) <= largeur:
            return n
        while len(n) > 3 and stringWidth(n + "…", police, taille) > largeur:
            n = n[:-1]
        return n.rstrip() + "…"

    def carte_barres(x, y, largeur, titre, sous_titre, items, coul, vide, hauteur=None):
        """Carte blanche avec barres horizontales. Retourne la hauteur utilisée."""
        h = hauteur or 40 + max(1, len(items)) * 15 + 8
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(x, y - 17, titre)
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(x, y - 28, nom_coupe(sous_titre, largeur - 24, "DMSans-Regular", 7))
        yy = y - 46
        if not items:
            c.setFont("DMSans-Regular", 8.5); c.drawString(x, yy, vide)
            return h
        vmax = max(v for _, v in items) or 1
        nom_w = min(110, largeur * 0.36)
        bx, bw = x + nom_w, largeur - 24 - nom_w - 22
        for nom, v in items:
            c.setFillColor(noir); c.setFont("DMSans-Medium", 8.5)
            c.drawString(x, yy, nom_coupe(nom, nom_w - 6))
            c.setFillColor(piste); c.rect(bx, yy - 2, bw, 9, stroke=0, fill=1)
            c.setFillColor(coul); c.rect(bx, yy - 2, max(3, bw * v / vmax), 9, stroke=0, fill=1)
            c.setFillColor(noir); c.setFont("DMSans-Bold", 8.5)
            c.drawRightString(x + largeur, yy, str(v))
            yy -= 15
        return h

    def deux_cartes(y, gauche, droite):
        """gauche/droite : (titre, sous-titre, items, couleur, texte si vide). Coupe en pages si besoin."""
        col = (LARG - 10) / 2
        g_items, d_items = list(gauche[2]), list(droite[2])
        premier = True
        h_total = 40 + max(1, len(g_items), len(d_items)) * 15 + 8
        y = garder_ensemble(y, h_total)
        while premier or g_items or d_items:
            dispo = int((y - 40 - 56) // 15)
            if dispo < 3:
                y = nouvelle_page(); continue
            g, d = g_items[:dispo], d_items[:dispo]
            g_items, d_items = g_items[dispo:], d_items[dispo:]
            suite = "" if premier else " (suite)"
            hg = carte_barres(M, y, col, gauche[0] + suite, gauche[1], g, gauche[3], gauche[4]) if (g or premier) else 0
            hd = carte_barres(M + col + 10, y, col, droite[0] + suite, droite[1], d, droite[3], droite[4]) if (d or premier) else 0
            y -= max(hg, hd) + 10
            premier = False
            if g_items or d_items:
                y = nouvelle_page()
        return y

    def colonnes_mois(y):
        h = 190
        y = place(y, h + 10)
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(M, y - 17, "Services prévus et effectués par mois")
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(M, y - 28, "Clair : services planifiés. Foncé : services rendus (ajouts compris). Un mois vide n'est pas encore rempli.")
        mois = b.par_mois
        haut = max([max(lm.compteurs.prevus, lm.compteurs.services) for lm in mois] or [1]) or 1
        zone_b, zone_h = y - h + 26, h - 26 - 52
        pas = (LARG - 24) / max(1, len(mois))
        bw = min(16, pas * 0.3)
        c.setStrokeColor(noir); c.setLineWidth(1.2); c.line(M, zone_b, W - M, zone_b)
        noms = ["", "Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]
        for i, lm in enumerate(mois):
            cx = M + pas * (i + 0.5)
            for k, (v, coul) in enumerate(((lm.compteurs.prevus, clair), (lm.compteurs.services, sapin))):
                bh = zone_h * v / haut
                x = cx - bw - 1 if k == 0 else cx + 1
                if v:
                    c.setFillColor(coul); c.rect(x, zone_b, bw, bh, stroke=0, fill=1)
                    c.setFillColor(sapin); c.setFont("ArchivoBlack-Regular", 7.5); c.drawCentredString(x + bw / 2, zone_b + bh + 3, str(v))
            c.setFillColor(gris); c.setFont("DMSans-Medium", 7.5)
            c.drawCentredString(cx, zone_b - 11, noms[lm.mois])
        return y - h - 12

    def jour_court(d):
        return f"{d.day} {['', 'janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'][d.month]}"

    def frequentation_par_dimanche(y):
        """Effectif de chaque dimanche (barres), dont les nouveaux venus (haut de barre en terre)."""
        cultes = [lc for lc in b.cultes if lc.effectif or lc.nouveaux]
        if not cultes:
            return y
        h = 200
        y = place(y, h + 10)
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(M, y - 17, "Fréquentation par dimanche")
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        moy = b.effectif_moyen
        c.drawString(M, y - 28, "Personnes présentes à chaque culte (hommes, femmes, ados, enfants). En terre : les nouveaux venus "
                     "du jour. Trait pointillé : la moyenne" + (f" ({moy})." if moy else "."))
        haut = max([(lc.effectif or 0) for lc in cultes] + [1])
        zone_b, zone_h = y - h + 30, h - 30 - 52
        pas = (LARG - 24) / len(cultes)
        bw = min(22, pas * 0.6)
        c.setStrokeColor(noir); c.setLineWidth(1.2); c.line(M, zone_b, W - M, zone_b)
        for i, lc in enumerate(cultes):
            cx = M + pas * (i + 0.5)
            v = lc.effectif or 0
            bh = zone_h * v / haut
            if v:
                c.setFillColor(sapin); c.rect(cx - bw / 2, zone_b, bw, bh, stroke=0, fill=1)
                if lc.nouveaux:
                    nh = min(bh, zone_h * lc.nouveaux / haut)
                    c.setFillColor(terre); c.rect(cx - bw / 2, zone_b + bh - nh, bw, nh, stroke=0, fill=1)
                c.setFillColor(sapin); c.setFont("ArchivoBlack-Regular", 7.5); c.drawCentredString(cx, zone_b + bh + 3, str(v))
            c.setFillColor(gris); c.setFont("DMSans-Medium", 6.5 if len(cultes) > 14 else 7.5)
            c.drawCentredString(cx, zone_b - 11, jour_court(lc.date))
        if moy:
            ym = zone_b + zone_h * moy / haut
            c.setStrokeColor(terre); c.setDash(3, 2); c.setLineWidth(0.8)
            c.line(M, ym, W - M, ym); c.setDash()
        return y - h - 12

    def carte_repartition(x, y, largeur):
        """Répartition moyenne d'un dimanche."""
        jeunes = [(lc.ados or 0) + (lc.enfants or 0) for lc in b.cultes if lc.ados is not None or lc.enfants is not None]
        items = [(lib, v) for lib, v in (("Hommes", b.hommes_moyen), ("Femmes", b.femmes_moyen),
                                         ("Ados", b.ados_moyen), ("Enfants", b.enfants_moyen)) if v is not None]
        return carte_barres(x, y, largeur, "Un dimanche moyen", "Nombre moyen de personnes par catégorie, sur les dimanches pointés.",
                            items, sapin, "Effectifs pas encore pointés sur la période.")

    def carte_nouveaux_mois(x, y, largeur):
        noms = ["", "Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
        items = [(noms[lm.mois], lm.nouveaux) for lm in b.par_mois if lm.cultes]
        if not any(v for _, v in items):
            items = []
        return carte_barres(x, y, largeur, "Nouveaux venus par mois", "Personnes venues pour la première fois.",
                            items, terre, "Aucun nouveau venu enregistré sur la période.")

    def liste_nouveaux(y):
        avec = [lc for lc in b.cultes if lc.nouveaux or lc.nouveaux_noms]
        if not avec:
            return y
        lignes = [(lc, _lignes(lc.nouveaux_noms or "Prénoms non renseignés", "DMSans-Regular", 8.5, LARG - 150)) for lc in avec]
        h = 40 + sum(4 + 12 * len(l) for _, l in lignes)
        y = garder_ensemble(y, h)
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(M, y - 17, f"Les nouveaux venus ({b.nouveaux_total})")
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(M, y - 28, "Date, nombre et prénoms, pour les accueillir et prendre de leurs nouvelles.")
        yy = y - 44
        for lc, noms in lignes:
            if yy - 12 * len(noms) < 40:
                y = nouvelle_page(); yy = y - 12
            c.setFillColor(noir); c.setFont("DMSans-Bold", 8.5)
            c.drawString(M, yy, jour_court(lc.date))
            c.setFillColor(terre); c.drawString(M + 90, yy, str(lc.nouveaux or "–"))
            c.setFillColor(noir if lc.nouveaux_noms else gris); c.setFont("DMSans-Regular", 8.5)
            for k, l in enumerate(noms):
                c.drawString(M + 120, yy - 12 * k, l)
            yy -= 4 + 12 * len(noms)
        return yy - 10

    def tendance_departements(y):
        """Tableau départements × mois : nombre de services assurés, case d'autant plus foncée qu'il y en a."""
        mois = [lm for lm in b.par_mois if lm.cultes]
        deps = [d for d, _ in b.par_departement]
        if not mois or not deps:
            return y
        ligne_h = 15
        h = 52 + ligne_h * (len(deps) + 1)
        y = garder_ensemble(y, h)
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(M, y - 17, "Tendance des départements")
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(M, y - 28, "Services assurés par département et par mois. Plus la case est foncée, plus le département a servi. "
                     "« Moy. » : par dimanche sur la période.")
        noms = ["", "Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]
        x0 = M + 150
        cols = len(mois) + 2
        cw = (W - M - x0) / cols
        yy = y - 44
        c.setFillColor(sapin); c.setFont("DMSans-Bold", 7.5)
        for j, lm in enumerate(mois):
            c.drawCentredString(x0 + cw * (j + 0.5), yy, noms[lm.mois])
        c.drawCentredString(x0 + cw * (len(mois) + 0.5), yy, "Total")
        c.drawCentredString(x0 + cw * (len(mois) + 1.5), yy, "Moy.")
        vmax = max([lm.departements.get(d, 0) for lm in mois for d in deps] + [1])
        nb_cultes = len(b.cultes) or 1
        for i, d in enumerate(deps):
            if yy - ligne_h * 2 < 40:
                y = nouvelle_page(); yy = y - 10
            yy -= ligne_h
            c.setFillColor(noir); c.setFont("DMSans-Medium", 8)
            c.drawString(M, yy, nom_coupe(d, 132, "DMSans-Medium", 8))
            total = 0
            for j, lm in enumerate(mois):
                v = lm.departements.get(d, 0)
                total += v
                t = v / vmax
                coul = _hex("#%02X%02X%02X" % tuple(round(a + (b_ - a) * t) for a, b_ in ((0xEE, 0x1D), (0xF2, 0x44), (0xEF, 0x33))))
                c.setFillColor(coul if v else piste)
                c.rect(x0 + cw * j + 1, yy - 4, cw - 2, 12, stroke=0, fill=1)
                if v:
                    c.setFillColor(blanc if t > 0.55 else noir); c.setFont("DMSans-Bold", 7.5)
                    c.drawCentredString(x0 + cw * (j + 0.5), yy, str(v))
            c.setFillColor(noir); c.setFont("DMSans-Bold", 8)
            c.drawCentredString(x0 + cw * (len(mois) + 0.5), yy, str(total))
            c.setFillColor(gris); c.setFont("DMSans-Regular", 8)
            c.drawCentredString(x0 + cw * (len(mois) + 1.5), yy, f"{total / nb_cultes:.1f}".replace(".", ","))
        return yy - 22

    def mini_colonnes(x, y, largeur, h, titre, sous_titre, etiquettes, series, dessus=None, moyenne=None, vide=""):
        """Carte avec colonnes verticales. series : [(valeurs, couleur)] côte à côte ; dessus : valeurs peintes
        en terre en haut de la 1re série (ex. nouveaux venus) ; moyenne : trait pointillé."""
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(x, y - 17, titre)
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(x, y - 28, nom_coupe(sous_titre, largeur - 24, "DMSans-Regular", 7))
        if not etiquettes or not any(v for vals, _ in series for v in vals):
            c.setFont("DMSans-Regular", 8.5); c.drawString(x, y - 46, vide)
            return
        haut = max([v for vals, _ in series for v in vals] + [1])
        zone_b, zone_h = y - h + 24, h - 24 - 50
        pas = (largeur - 24) / len(etiquettes)
        bw = min(16 if len(series) > 1 else 20, pas * (0.32 if len(series) > 1 else 0.6))
        c.setStrokeColor(noir); c.setLineWidth(1.2); c.line(x, zone_b, x + largeur, zone_b)
        petit = len(etiquettes) > 10
        for i, et in enumerate(etiquettes):
            cx = x + pas * (i + 0.5)
            n = len(series)
            for k, (vals, coul) in enumerate(series):
                v = vals[i] or 0
                bx = cx - n * bw / 2 - (n - 1) + k * (bw + 2)
                bh = zone_h * v / haut
                if v:
                    c.setFillColor(coul); c.rect(bx, zone_b, bw, bh, stroke=0, fill=1)
                    if k == 0 and dessus and dessus[i]:
                        nh = min(bh, zone_h * dessus[i] / haut)
                        c.setFillColor(terre); c.rect(bx, zone_b + bh - nh, bw, nh, stroke=0, fill=1)
                    c.setFillColor(sapin); c.setFont("ArchivoBlack-Regular", 6.5 if petit else 8)
                    c.drawCentredString(bx + bw / 2, zone_b + bh + 3, str(v))
            c.setFillColor(gris); c.setFont("DMSans-Medium", 6 if petit else 7.5)
            c.drawCentredString(cx, zone_b - 10, et)
        if moyenne:
            ym = zone_b + zone_h * moyenne / haut
            c.setStrokeColor(terre); c.setDash(3, 2); c.setLineWidth(0.8)
            c.line(x, ym, x + largeur, ym); c.setDash()

    def carte_nouveaux_resume(x, y, largeur, h):
        c.setFillColor(_hex("#F3F6F4")); c.rect(x - 10, y - h, largeur + 10, h, stroke=0, fill=1)
        c.setFillColor(noir); c.setFont("DMSans-Bold", 12)
        c.drawString(x, y - 17, f"Nouveaux venus ({b.nouveaux_total})")
        c.setFillColor(gris); c.setFont("DMSans-Regular", 7)
        c.drawString(x, y - 28, "Qui est venu pour la première fois, et quand.")
        avec = [lc for lc in b.cultes if lc.nouveaux or lc.nouveaux_noms]
        yy = y - 46
        if not avec:
            c.setFont("DMSans-Regular", 8.5); c.drawString(x, yy, "Aucun nouveau venu enregistré sur la période.")
            return
        place_max = int((h - 52) // 14)
        for k, lc in enumerate(avec):
            if k == place_max - 1 and len(avec) > place_max:
                c.setFillColor(gris); c.setFont("DMSans-Regular", 8)
                c.drawString(x, yy, f"… et {len(avec) - k} autre(s) dimanche(s) : liste complète plus loin.")
                break
            c.setFillColor(noir); c.setFont("DMSans-Bold", 8.5)
            c.drawString(x, yy, jour_court(lc.date))
            c.setFillColor(terre); c.drawString(x + 62, yy, str(lc.nouveaux or "–"))
            c.setFillColor(noir if lc.nouveaux_noms else gris); c.setFont("DMSans-Regular", 8.5)
            c.drawString(x + 82, yy, nom_coupe(lc.nouveaux_noms or "prénoms non renseignés", largeur - 94, "DMSans-Regular", 8.5))
            yy -= 14

    def tableau_de_bord(y):
        """Page 1 : le tableau de bord complet de la période (mois, trimestre, semestre ou année)."""
        t = b.total
        rec = b.record
        jeunes = [(lc.ados or 0) + (lc.enfants or 0) for lc in b.cultes if lc.ados is not None or lc.enfants is not None]
        nm = b.nouveaux_moyen
        n_eff = b.cultes_avec_effectif
        # Bandeau : le taux de présence en très grand, puis une bande de chiffres clés sur toute la largeur
        bh = 196
        c.setFillColor(sapin); c.rect(0, H - bh, W, bh, stroke=0, fill=1)
        try:
            mark = ImageReader(str(ASSETS / ("icc-logo.png" if organisation == "icc" else "mark-white.png")))
            mw, mh = mark.getSize()
            c.drawImage(mark, W - M - 28 * mw / mh, H - 30 - 28, height=28, width=28 * mw / mh, mask="auto")
        except Exception:  # noqa: BLE001
            pass
        c.setFillColor(menthe); c.setFont("DMSans-Medium", 10.5)
        c.drawString(M, H - 44, f"{nom_eglise}, {titre_periode}")
        grand = f"{t.taux} %" if t.taux is not None else "–"
        taille = 92
        c.setFillColor(blanc); c.setFont("ArchivoBlack-Regular", taille)
        c.drawString(M - 4, H - 150, grand)
        gx = M + stringWidth(grand, "ArchivoBlack-Regular", taille) + 20
        n = len(b.cultes)
        if t.prevus:
            phrase = [(f"{t.presents} services assurés sur {t.prevus}.", "DMSans-Bold"),
                      ("C'est le taux de présence des STAR sur " + ("le dimanche pointé." if n == 1 else f"les {n} dimanches pointés."), "DMSans-Regular")]
        else:
            phrase = [("Aucun service pointé sur la période.", "DMSans-Bold")]
        mots = [(m, f) for texte, f in phrase for m in texte.split()]
        lignes, cour, lw = [], [], 0
        largeur_txt = W - M - gx
        for m, f in mots:
            mw_ = stringWidth(m + " ", f, 12)
            if cour and lw + mw_ > largeur_txt:
                lignes.append(cour); cour, lw = [], 0
            cour.append((m, f)); lw += mw_
        if cour:
            lignes.append(cour)
        ly = H - 150 + 8 + (len(lignes) - 1) * 16 - 4 * (len(lignes) > 2)
        for ligne in lignes:
            lx = gx
            for m, f in ligne:
                c.setFillColor(blanc if f == "DMSans-Bold" else menthe); c.setFont(f, 12)
                c.drawString(lx, ly, m); lx += stringWidth(m + " ", f, 12)
            ly -= 16
        y = tuiles(H - bh, [
            ("par dimanche", b.effectif_moyen, False),
            ("record" + (f", {jour_court(rec.date)}" if rec else ""), rec.effectif if rec else None, False),
            ("STAR actives", b.stars_actives, False),
            ("nouveaux venus", b.nouveaux_total, False),
            ("services manqués", t.absences, bool(t.absences)),
        ], x0=0, largeur=W, h=58)
        y -= 10
        col = (LARG - 10) / 2
        # Graphiques : fréquentation par dimanche | services prévus / assurés (par mois, ou par dimanche pour un mois)
        hc = 150
        frq = [lc for lc in b.cultes if lc.effectif or lc.nouveaux]
        mini_colonnes(M, y, col, hc, "Fréquentation par dimanche",
                      "Présents à chaque culte. Terre : nouveaux venus. Pointillé : moyenne.",
                      [jour_court(lc.date) for lc in frq], [([lc.effectif or 0 for lc in frq], sapin)],
                      dessus=[lc.nouveaux or 0 for lc in frq], moyenne=b.effectif_moyen,
                      vide="Effectifs pas encore pointés.")
        if periode_nom:
            noms = ["", "Janv.", "Févr.", "Mars", "Avr.", "Mai", "Juin", "Juil.", "Août", "Sept.", "Oct.", "Nov.", "Déc."]
            mois = b.par_mois
            mini_colonnes(M + col + 10, y, col, hc, "Services par mois", "Clair : prévus. Foncé : services rendus (ajouts compris).",
                          [noms[lm.mois] for lm in mois],
                          [([lm.compteurs.prevus for lm in mois], clair), ([lm.compteurs.services for lm in mois], sapin)],
                          vide="Aucun service sur la période.")
        else:
            mini_colonnes(M + col + 10, y, col, hc, "Services par dimanche", "Clair : prévus. Foncé : services rendus (ajouts compris).",
                          [jour_court(lc.date) for lc in b.cultes],
                          [([lc.compteurs.prevus for lc in b.cultes], clair), ([lc.compteurs.services for lc in b.cultes], sapin)],
                          vide="Aucun service sur la période.")
        y -= hc + 10
        ht = 40 + 8 * 15 + 8
        carte_barres(M, y, col, "Top STAR", "Les personnes qui ont servi le plus souvent.", b.effectues[:8], sapin,
                     "Aucun service sur la période.", hauteur=ht)
        carte_barres(M + col + 10, y, col, "Services manqués", "Personnes prévues qui n'ont pas servi (échanges exclus).",
                     b.manques[:8], terre, "Aucun service manqué sur la période.", hauteur=ht)
        y -= ht + 10
        hb = max(110, min(ht, y - 40))
        nb = int((hb - 48) // 15)
        carte_barres(M, y, col, "Départements les plus actifs", "Services assurés par département sur la période.",
                     b.par_departement[:nb], vert, "Aucun service sur la période.", hauteur=hb)
        carte_nouveaux_resume(M + col + 10, y, col, hb)
        return y - hb - 10

    # ----- Page 1 -----
    fond_page()
    titre_periode = {"annee": f"année {b.periode.annee}", "semestre": None, "trimestre": None}.get(b.periode.type)
    titre_periode = titre_periode or b.periode.libelle
    y = H
    tableau_de_bord(y)

    # ----- Pages suivantes : le détail -----
    y = nouvelle_page()
    if periode_nom:
        y = bande(y, "Services", besoin=200)
        y = colonnes_mois(y)
        y = deux_cartes(y, ("Top 10 des STAR", "Les 10 personnes qui ont servi le plus souvent sur la période.",
                            b.effectues[:10], sapin, "Aucun service sur la période."),
                        ("Top 10 des services manqués", "Personnes prévues qui ont le plus souvent manqué leur service.",
                         b.manques[:10], terre, "Aucun service manqué sur la période."))
    y = bande(y, "Fréquentation et nouveaux venus", besoin=200)
    y = frequentation_par_dimanche(y)
    col = (LARG - 10) / 2
    y = place(y, 40 + 12 * 15 + 8)
    hg = carte_repartition(M, y, col)
    hd = carte_nouveaux_mois(M + col + 10, y, col)
    y -= max(hg, hd) + 10
    y = liste_nouveaux(y)

    # ----- Tendance des départements -----
    if b.par_departement:
        y = bande(y, "Départements", besoin=120)
        y = tendance_departements(y)

    for lm in b.par_mois:
        if not lm.cultes and periode_nom:
            continue
        y = bande(y, f"{MOIS_FR[lm.mois]} {lm.annee}")
        y = tuiles_services(y, lm.compteurs, [("Moyenne", lm.effectif_moyen, False, "personnes / dimanche" if lm.effectif_moyen else ""),
                                              ("Nouveaux venus", lm.nouveaux, False)])
        y = deux_cartes(y, (f"{MOIS_FR[lm.mois]} : services effectués", "Nombre de fois où chaque STAR a servi ce mois-ci.",
                            lm.effectues, vert, "Aucun service pointé ce mois-ci."),
                        (f"{MOIS_FR[lm.mois]} : services manqués", "Nombre de fois où chaque personne prévue n'a pas servi.",
                         lm.manques, terre, "Aucun service manqué ce mois-ci."))

    # ----- Détail par culte (effectifs comme dans le Sheet) -----
    y = bande(y, "Détail par culte", besoin=40 + 17 * min(len(b.cultes), 6))
    colonnes = [("Date", M + 8)] + [(lib, M + 108 + 46 * i) for i, lib in enumerate(
        ("Hommes", "Femmes", "Ados", "Enfants", "Total", "Nouveaux", "Services", "Présence", "Manqués"))]
    def entete(y):
        c.setFillColor(sapin); c.setFont("DMSans-Bold", 8)
        for lib, x in colonnes:
            c.drawString(x, y, lib)
        return y - 6
    y = entete(y)
    for lc in b.cultes:
        if y - 18 < 40:
            y = entete(nouvelle_page())  # suite du tableau : on répète les titres de colonnes
        cp = lc.compteurs
        c.setStrokeColor(piste); c.setLineWidth(0.8); c.line(M, y - 13, W - M, y - 13)
        vals = [f"{lc.date.day} {MOIS_FR[lc.date.month].lower()}",
                "–" if lc.hommes is None else str(lc.hommes), "–" if lc.femmes is None else str(lc.femmes),
                "–" if lc.ados is None else str(lc.ados), "–" if lc.enfants is None else str(lc.enfants),
                "–" if lc.effectif is None else str(lc.effectif), "–" if not lc.nouveaux else str(lc.nouveaux),
                str(cp.services), "–" if cp.taux is None else f"{cp.taux} %", str(cp.absences)]
        for (lib, x), v in zip(colonnes, vals):
            c.setFillColor(terre if lib == "Manqués" and cp.absences else noir)
            c.setFont("DMSans-Bold" if lib in ("Date", "Total") else "DMSans-Regular", 8.5)
            c.drawString(x, y - 9, v)
        y -= 17

    pied()
    c.showPage()
    c.save()
    return buf.getvalue()


def _aujourdhui():
    from .services import aujourdhui
    return aujourdhui()


def stats_arrondi(x):
    from .stats import arrondi
    return arrondi(x)


# ---------------------------------------------------------------------------
# Planning de prédication en image (JPG à envoyer aux prédicateurs)
# ---------------------------------------------------------------------------
JOURS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def nom_fichier_predication(nom: Optional[str], annee: int, mois: int) -> str:
    base = unicodedata.normalize("NFKD", nom or "tous").encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-zA-Z0-9]+", "_", base).strip("_").lower() or "predicateur"
    return f"predication_{base}_{mois:02d}_{annee}.jpg"


def image_predication(nom_eglise: str, couleur: dict, organisation: str, annee: int, mois: int,
                      lignes, titre: str, sous_titre: str, vide: str, style: str = "bandeau") -> bytes:
    """Image 1080 × 1350 (format portrait des messageries) aux couleurs de l'église.

    ``lignes`` : liste de (date, texte principal, discret). Une ligne « discrète » est atténuée (culte unique).
    ``style`` : « vert » (fond couleur de l'église), « blanc », « bandeau » (en-tête coloré, liste sur blanc), « nuit »."""
    from PIL import Image, ImageDraw, ImageFont

    W, H, M = 1080, 1350, 84
    fonte = lambda nom, t: ImageFont.truetype(str(ASSETS_FONTS / f"{nom}.ttf"), t)  # noqa: E731
    rgb = lambda h: tuple(int(h.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))  # noqa: E731
    mix = lambda a, b, t: tuple(int(x * (1 - t) + y * t) for x, y in zip(a, b))  # noqa: E731
    acc, clair, blanc, noir = rgb(couleur["acc"]), rgb(couleur["light"]), (255, 255, 255), (17, 18, 17)
    gris = (107, 109, 115)
    if style == "blanc":
        P = dict(fond=blanc, haut=blanc, titre=noir, second=gris, numero=acc, texte=noir, discret=None,
                 date=acc, filet=(226, 227, 223), logo="teinte", filigrane=(acc, 0.22), bande=0)
    elif style == "bandeau":
        P = dict(fond=blanc, haut=acc, titre=blanc, second_haut=clair, second=gris, numero=acc, texte=noir,
                 discret=None, date=acc, filet=(226, 227, 223), logo="blanc", filigrane=(acc, 0.22), bande=540)
    elif style == "nuit":
        P = dict(fond=(22, 24, 23), haut=(22, 24, 23), titre=blanc, second=(160, 163, 158), numero=mix(acc, blanc, 0.45),
                 texte=blanc, discret=(178, 181, 176), filet=(48, 52, 50), logo="blanc", filigrane=(blanc, 0.05), bande=0)
    else:
        P = dict(fond=acc, haut=acc, titre=blanc, second=clair, numero=blanc, texte=blanc, discret=clair,
                 filet=mix(clair, acc, 0.4), logo="blanc", filigrane=(blanc, 0.14), bande=0)
    P.setdefault("second_haut", P["second"])
    P.setdefault("date", P["second"])
    if P["discret"] is None:  # pas d'atténuation : les cultes uniques se lisent comme les autres dimanches
        P["discret_num"], P["discret"] = P["numero"], P["texte"]
    else:
        P["discret_num"] = P["discret"]

    im = Image.new("RGB", (W, H), P["fond"])
    d = ImageDraw.Draw(im)
    if P["bande"]:
        d.rectangle((0, 0, W, P["bande"]), fill=P["haut"])

    def logo(fichier, hauteur, couleur_, alpha):
        img = Image.open(ASSETS / fichier).convert("RGBA")
        img = img.resize((int(img.width * hauteur / img.height), hauteur), Image.LANCZOS)
        a_ = img.getchannel("A").point(lambda v: min(255, int(v * alpha)))
        teinte = Image.new("RGBA", img.size, couleur_ + (0,))
        teinte.putalpha(a_)
        return teinte

    # Grand filigrane en bas à droite, puis logo et nom de l'église en haut
    x_nom = M
    try:
        fc, fa = P["filigrane"]
        g = logo("mark-white.png", 900, fc, fa)
        im.paste(g, (W - g.width + 160, H - 900 + 120), g)
        coul_logo = blanc if P["logo"] == "blanc" else acc
        m = logo("icc-logo.png" if organisation == "icc" else "mark-white.png", 92, coul_logo, 3)
        im.paste(m, (M, M), m)
        x_nom = M + m.width + 28
    except Exception:  # noqa: BLE001
        pass

    def coupe(texte, police, largeur):
        mots, res, cour = texte.split(), [], ""
        for mot in mots:
            essai = (cour + " " + mot).strip()
            if d.textlength(essai, font=police) <= largeur or not cour:
                cour = essai
            else:
                res.append(cour); cour = mot
        if cour:
            res.append(cour)
        return res

    p_nom = fonte("Inter-Bold", 38)
    nom = nom_eglise
    while d.textlength(nom, font=p_nom) > W - M - x_nom and len(nom) > 4:
        nom = nom.rstrip("…")[:-1].rstrip() + "…"
    # même teinte que le logo (blanc ou couleur de l'église, à demi fondu dans le fond)
    teinte_nom = mix(P["haut"], blanc if P["logo"] == "blanc" else acc, 0.47)
    d.text((x_nom, M + 46), nom, font=p_nom, fill=teinte_nom, anchor="lm")

    y = 300
    if sous_titre:
        d.text((M, y), sous_titre, font=fonte("Inter-SemiBold", 36), fill=P["second_haut"])
        y += 62
    t = 118
    police = fonte("InterDisplay-ExtraBold", t)
    while t > 70 and any(d.textlength(l, font=police) > W - 2 * M for l in coupe(titre, police, W - 2 * M)):
        t -= 6; police = fonte("InterDisplay-ExtraBold", t)
    for l in coupe(titre, police, W - 2 * M)[:2]:
        d.text((M - 4, y), l, font=police, fill=P["titre"])
        y += int(t * 0.98)
    d.text((M, y + 6), f"{MOIS_FR[mois]} {annee}", font=fonte("Inter-SemiBold", 40), fill=P["second_haut"])
    y += 100
    if P["bande"]:
        y = max(y, P["bande"] + 40)

    if not lignes:
        d.text((M, y + 30), vide, font=fonte("Inter-Regular", 38), fill=P["second"])
    else:
        n = len(lignes)
        pas = min(150, (H - 120 - y) // max(1, n))
        grand_t = min(96, int(pas * 0.66))
        premier = not P["bande"]
        for jour, principal, discret in lignes:
            if premier or y > P["bande"] + 41:
                d.line((M, y, W - M, y), fill=P["filet"], width=2)
            premier = True
            haut = y + (pas - grand_t) // 2 - 6
            d.text((M - 2, haut), f"{jour.day:02d}", font=fonte("InterDisplay-ExtraBold", grand_t),
                   fill=P["discret_num"] if discret else P["numero"])
            x = M + int(grand_t * 1.45) + 24
            larg = W - M - x
            p1 = fonte("Inter-Bold", 40 if pas >= 120 else 34)
            texte = coupe(principal, p1, larg)[:2]
            ty = y + pas // 2 - (len(texte) * 46 + 36) // 2
            d.text((x, ty), f"{JOURS_FR[jour.weekday()].capitalize()} {jour.day} {MOIS_FR[jour.month].lower()}",
                   font=fonte("Inter-SemiBold", 28), fill=P["date"])
            ty += 38
            for l in texte:
                d.text((x, ty), l, font=p1, fill=P["discret"] if discret else P["texte"])
                ty += 46
            y += pas
        d.line((M, y, W - M, y), fill=P["filet"], width=2)

    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True)
    return buf.getvalue()


def nom_fichier_calendrier(annee: int, mois: int) -> str:
    return f"evenements_{mois:02d}_{annee}.jpg"


def image_calendrier(nom_eglise: str, couleur: dict, organisation: str, cal) -> bytes:
    """Calendrier mensuel des événements en image JPG (1080 de large, hauteur selon le nombre d'événements).

    Même design que l'image de prédication « bandeau » : en-tête à la couleur de l'église, grille du mois
    sur fond blanc (jours d'événement en pastille), puis la liste détaillée des événements."""
    from PIL import Image, ImageDraw, ImageFont
    from app.services import heure_fr

    W, M = 1080, 84
    fonte = lambda nom, t: ImageFont.truetype(str(ASSETS_FONTS / f"{nom}.ttf"), t)  # noqa: E731
    rgb = lambda h: tuple(int(h.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))  # noqa: E731
    mix = lambda a, b, t: tuple(int(x * (1 - t) + y * t) for x, y in zip(a, b))  # noqa: E731
    acc, clair, blanc, noir = rgb(couleur["acc"]), rgb(couleur["light"]), (255, 255, 255), (17, 18, 17)
    gris, filet = (107, 109, 115), (226, 227, 223)
    doux = mix(acc, blanc, 0.86)

    mesure = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    def coupe(texte, police, largeur, max_lignes=2):
        mots, res, cour = texte.split(), [], ""
        for mot in mots:
            essai = (cour + " " + mot).strip()
            if mesure.textlength(essai, font=police) <= largeur or not cour:
                cour = essai
            else:
                res.append(cour); cour = mot
        if cour:
            res.append(cour)
        if len(res) > max_lignes:
            res = res[:max_lignes]
            res[-1] = res[-1] + "…"
        out = []
        for l in res:
            while mesure.textlength(l, font=police) > largeur and len(l) > 2:
                l = l.rstrip("…")[:-1].rstrip() + "…"
            out.append(l)
        return out

    def quand(it):
        c = MOIS_FR[it.debut.month].lower()
        if it.fin > it.debut:
            if it.fin.month == it.debut.month:
                txt = f"Du {it.debut.day} au {it.fin.day} {c}"
            else:
                txt = f"Du {it.debut.day} {c} au {it.fin.day} {MOIS_FR[it.fin.month].lower()}"
        else:
            txt = f"{JOURS_FR[it.debut.weekday()].capitalize()} {it.debut.day} {c}"
        return txt + (f" · {heure_fr(it.heure)}" if it.heure else "")

    # Mise en page verticale
    bande = 430
    cell_w = (W - 2 * M) / 7
    cell_h = 100
    grille_y = bande + 64
    entete_h = 52
    fin_grille = grille_y + entete_h + len(cal.semaines) * cell_h
    items = cal.items
    p_titre, p_quand, p_lieu = fonte("Inter-Bold", 38), fonte("Inter-SemiBold", 28), fonte("Inter-Regular", 28)
    lignes_items = []
    for it in items:
        titre = coupe(it.titre, p_titre, W - 2 * M - 40)
        lieu = coupe(it.lieu, p_lieu, W - 2 * M - 40, 1) if it.lieu else []
        h = 26 + 38 + len(titre) * 48 + len(lieu) * 38 + 22
        lignes_items.append((it, titre, lieu, h))
    liste_y = fin_grille + 70
    H = max(1350, liste_y + 70 + (sum(h for *_, h in lignes_items) if items else 80) + 90)

    im = Image.new("RGB", (W, H), blanc)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, bande), fill=acc)

    def logo(fichier, hauteur, couleur_, alpha):
        img = Image.open(ASSETS / fichier).convert("RGBA")
        img = img.resize((int(img.width * hauteur / img.height), hauteur), Image.LANCZOS)
        a_ = img.getchannel("A").point(lambda v: min(255, int(v * alpha)))
        teinte = Image.new("RGBA", img.size, couleur_ + (0,))
        teinte.putalpha(a_)
        return teinte

    x_nom = M
    try:
        g = logo("mark-white.png", 900, acc, 0.12)
        im.paste(g, (W - g.width + 160, H - 900 + 120), g)
        m = logo("icc-logo.png" if organisation == "icc" else "mark-white.png", 92, blanc, 3)
        im.paste(m, (M, M), m)
        x_nom = M + m.width + 28
    except Exception:  # noqa: BLE001
        pass
    p_nom = fonte("Inter-Bold", 38)
    nom = nom_eglise or ""
    while d.textlength(nom, font=p_nom) > W - M - x_nom and len(nom) > 4:
        nom = nom.rstrip("…")[:-1].rstrip() + "…"
    d.text((x_nom, M + 46), nom, font=p_nom, fill=mix(acc, blanc, 0.47), anchor="lm")

    d.text((M - 4, 236), "Événements", font=fonte("InterDisplay-ExtraBold", 112), fill=blanc)
    d.text((M, 366), f"{MOIS_FR[cal.mois]} {cal.annee}", font=fonte("Inter-SemiBold", 40), fill=clair)

    # Grille du mois
    p_sem, p_num = fonte("Inter-SemiBold", 26), fonte("Inter-Bold", 36)
    for k, lettre in enumerate(["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]):
        cx = M + cell_w * (k + 0.5)
        d.text((cx, grille_y + 18), lettre, font=p_sem, fill=acc if k == 6 else gris, anchor="mm")
    d.line((M, grille_y + entete_h - 8, W - M, grille_y + entete_h - 8), fill=filet, width=2)
    for s, semaine in enumerate(cal.semaines):
        cy = grille_y + entete_h + cell_h * s + cell_h / 2
        for k, jour in enumerate(semaine):
            if jour.month != cal.mois:
                continue
            cx = M + cell_w * (k + 0.5)
            du_jour = cal.du_jour(jour)
            if du_jour:
                r = 38
                evt = any(not i.unique for i in du_jour)
                if evt:
                    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=acc)
                    coul = blanc
                else:  # culte unique seul : pastille claire
                    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=doux)
                    coul = acc
            else:
                coul = noir
            d.text((cx, cy), str(jour.day), font=p_num, fill=coul, anchor="mm")
    d.line((M, fin_grille + 10, W - M, fin_grille + 10), fill=filet, width=2)

    # Liste des événements
    y = liste_y
    if not items:
        d.text((M, y + 20), "Aucun événement ce mois-ci.", font=fonte("Inter-Regular", 38), fill=gris)
    for it, titre, lieu, h in lignes_items:
        d.rounded_rectangle((M, y + 30, M + 8, y + h - 26), radius=4, fill=doux if it.unique else acc)
        x = M + 40
        ty = y + 26
        d.text((x, ty), quand(it), font=p_quand, fill=acc)
        ty += 40
        for l in titre:
            d.text((x, ty), l, font=p_titre, fill=noir)
            ty += 48
        for l in lieu:
            d.text((x, ty), l, font=p_lieu, fill=gris)
            ty += 38
        y += h

    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True)
    return buf.getvalue()
