/* Planning EJP — interactions légères (aucune dépendance). */
(function () {
  "use strict";

  /* --- Toasts : disparition automatique --- */
  document.querySelectorAll(".toast").forEach(function (toast, i) {
    var close = function () {
      toast.classList.add("is-leaving");
      setTimeout(function () { toast.remove(); }, 220);
    };
    var btn = toast.querySelector("button");
    if (btn) btn.addEventListener("click", close);
    if (!toast.classList.contains("toast-erreur")) setTimeout(close, 5000 + i * 600);
  });

  /* --- Confirmation avant les actions destructrices --- */
  var dialog = document.getElementById("confirm-dialog");
  var pendingForm = null;
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute("data-confirm");
    if (!msg || form.dataset.confirmed === "1") return;
    e.preventDefault();
    if (!dialog || typeof dialog.showModal !== "function") {
      if (window.confirm(msg)) { form.dataset.confirmed = "1"; form.requestSubmit ? form.requestSubmit() : form.submit(); }
      return;
    }
    pendingForm = form;
    dialog.querySelector("[data-confirm-title]").textContent = form.getAttribute("data-confirm-title") || "Confirmer";
    dialog.querySelector("[data-confirm-text]").textContent = msg;
    dialog.querySelector("[data-confirm-button]").textContent = form.getAttribute("data-confirm-ok") || "Supprimer";
    dialog.showModal();
  }, true);
  if (dialog) {
    dialog.addEventListener("close", function () {
      if (dialog.returnValue === "ok" && pendingForm) {
        pendingForm.dataset.confirmed = "1";
        pendingForm.submit();
      }
      pendingForm = null;
    });
  }

  /* --- Bouton en état de chargement lors d'un envoi --- */
  document.addEventListener("submit", function (e) {
    if (e.defaultPrevented) return;
    var btn = e.target.querySelector("[data-loading]");
    if (btn) { btn.classList.add("is-loading"); btn.setAttribute("aria-busy", "true"); }
  });

  /* --- Afficher / masquer le mot de passe --- */
  document.querySelectorAll("[data-toggle-password]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var input = document.getElementById(btn.getAttribute("data-toggle-password"));
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-pressed", String(show));
      btn.setAttribute("aria-label", show ? "Masquer le mot de passe" : "Afficher le mot de passe");
    });
  });

  /* --- Recherche + filtre par rôle dans une liste --- */
  document.querySelectorAll("[data-filter-list]").forEach(function (root) {
    var input = root.querySelector("[data-filter-input]");
    var items = Array.prototype.slice.call(root.querySelectorAll("[data-filter-item]"));
    var chips = Array.prototype.slice.call(root.querySelectorAll("[data-filter-chip]"));
    var counter = root.querySelector("[data-filter-count]");
    var empty = root.querySelector("[data-filter-empty]");
    var activeRole = "";
    var normalize = function (s) { return (s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, ""); };
    var apply = function () {
      var q = normalize(input ? input.value : "");
      var visible = 0;
      items.forEach(function (it) {
        var okText = !q || normalize(it.textContent).indexOf(q) !== -1;
        var roles = (it.getAttribute("data-roles") || "").split(",");
        var okRole = !activeRole || roles.indexOf(activeRole) !== -1;
        var show = okText && okRole;
        it.hidden = !show;
        if (show) visible++;
      });
      if (counter) counter.textContent = visible;
      if (empty) empty.hidden = visible !== 0;
    };
    if (input) input.addEventListener("input", apply);
    chips.forEach(function (chip) {
      chip.addEventListener("click", function () {
        activeRole = chip.getAttribute("data-filter-chip");
        chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c === chip)); });
        apply();
      });
    });
  });

  /* --- Compteur de sélection (affectation) --- */
  document.querySelectorAll("[data-pick-count]").forEach(function (out) {
    var form = out.closest("form");
    var quota = parseInt(out.getAttribute("data-quota"), 10) || 1;
    var update = function () {
      var n = form.querySelectorAll("input[type=checkbox]:checked").length;
      out.textContent = n + " / " + quota;
      out.className = "counter " + (n > quota ? "over" : n === quota ? "ok" : "low");
    };
    form.addEventListener("change", update);
    update();
  });
  /* --- Suggestions de noms : menu maison (le <datalist> natif est peu fiable sur iPhone) ---
     Utilisation : <input data-suggest="id-d-un-script-json"> ; le JSON est une liste de noms. */
  (function () {
    var box = null, cur = null, items = [], idx = -1, cache = {}, hideTimer = null;
    var MAX = 6;
    var norm = function (s) { return (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); };
    function source(input) {
      var id = input.getAttribute("data-suggest");
      if (!(id in cache)) {
        var el = document.getElementById(id), data = [];
        try { data = JSON.parse(el ? el.textContent : "[]"); } catch (e) {}
        cache[id] = (Array.isArray(data) ? data : []).map(function (n) { return { n: String(n), k: norm(String(n)) }; });
      }
      return cache[id];
    }
    function ensure() {
      if (box) return box;
      box = document.createElement("ul");
      box.className = "suggest"; box.setAttribute("role", "listbox"); box.hidden = true;
      box.addEventListener("mousedown", function (e) { e.preventDefault(); });   // l'input garde le focus
      box.addEventListener("click", function (e) {
        var li = e.target.closest("li"); if (li) pick(li.getAttribute("data-v"));
      });
      document.body.appendChild(box);
      return box;
    }
    function hide() { if (box) box.hidden = true; items = []; idx = -1; if (cur) cur.removeAttribute("aria-expanded"); }
    function place() {
      if (!box || box.hidden || !cur) return;
      var r = cur.getBoundingClientRect(), vv = window.visualViewport;
      var bas = vv ? vv.offsetTop + vv.height : window.innerHeight;
      var h = box.offsetHeight, sx = window.pageXOffset, sy = window.pageYOffset;
      box.style.left = (r.left + sx) + "px"; box.style.width = r.width + "px";
      // Pas assez de place sous le champ (clavier du téléphone) : on ouvre au-dessus.
      var dessus = bas - r.bottom < h + 8 && r.top > h + 8;
      box.style.top = (dessus ? r.top + sy - h - 4 : r.bottom + sy + 4) + "px";
    }
    function render(input) {
      var q = norm(input.value);
      if (!q) { hide(); return; }
      var res = [];
      source(input).forEach(function (m) {
        if (m.k === q) return;
        var i = m.k.indexOf(q);
        if (i === -1) return;
        res.push({ n: m.n, score: i === 0 ? 0 : m.k.indexOf(" " + q) !== -1 ? 1 : 2 });
      });
      res.sort(function (a, b) { return a.score - b.score; });
      items = res.slice(0, MAX); idx = -1; cur = input;
      if (!items.length) { hide(); return; }
      var ul = ensure();
      ul.innerHTML = "";
      items.forEach(function (m, i) {
        var li = document.createElement("li");
        li.setAttribute("role", "option"); li.setAttribute("data-v", m.n); li.setAttribute("data-i", i);
        li.textContent = m.n; ul.appendChild(li);
      });
      ul.hidden = false; input.setAttribute("aria-expanded", "true");
      place();
    }
    function mark(i) {
      idx = i;
      Array.prototype.forEach.call(box.children, function (li, j) { li.classList.toggle("is-on", j === i); });
    }
    function pick(v) {
      if (!cur) return;
      var input = cur;
      input.value = v;
      hide();
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    document.addEventListener("input", function (e) {
      var t = e.target;
      if (t && t.matches && t.matches("input[data-suggest]") && e.isTrusted !== false) render(t);
    });
    document.addEventListener("focusin", function (e) {
      var t = e.target;
      clearTimeout(hideTimer);
      if (t && t.matches && t.matches("input[data-suggest]")) { t.setAttribute("autocapitalize", "words"); t.setAttribute("autocorrect", "off"); t.spellcheck = false; cur = t; render(t); }
      else hide();
    });
    document.addEventListener("focusout", function (e) {
      if (e.target === cur) hideTimer = setTimeout(hide, 180);
    });
    document.addEventListener("keydown", function (e) {
      if (!box || box.hidden || e.target !== cur) return;
      if (e.key === "ArrowDown") { e.preventDefault(); mark((idx + 1) % items.length); }
      else if (e.key === "ArrowUp") { e.preventDefault(); mark(idx <= 0 ? items.length - 1 : idx - 1); }
      else if (e.key === "Enter" && idx >= 0) { e.preventDefault(); pick(items[idx].n); }
      else if (e.key === "Escape") hide();
    });
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    if (window.visualViewport) window.visualViewport.addEventListener("resize", place);
  })();

  // Téléchargements (PDF, Excel) : sur téléphone, l'app ouverte depuis l'écran d'accueil affiche le PDF sans aucun
  // bouton pour l'enregistrer. On récupère le fichier puis on ouvre la feuille de partage (Enregistrer, Fichiers,
  // WhatsApp…), avec un bouton de secours si le navigateur refuse.
  (function () {
    var mobile = /iPhone|iPad|iPod|Android/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    function nomFichier(rep, url) {
      var cd = rep.headers.get("content-disposition") || "";
      var m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
      return m ? decodeURIComponent(m[1]) : url.split("/").pop().split("?")[0];
    }
    function secours(file, url) {
      var old = document.getElementById("dl-secours"); if (old) old.remove();
      var ov = document.createElement("div"); ov.id = "dl-secours"; ov.className = "dr-apercu";
      ov.innerHTML = '<div class="dr-apercu-box"><p style="font-size:16px;opacity:1;font-weight:600"></p>' +
        '<div class="dr-apercu-actions"><button type="button" class="btn btn-acc" data-act="save">Enregistrer / partager</button>' +
        '<button type="button" class="btn" data-act="close">Fermer</button></div></div>';
      ov.querySelector("p").textContent = file.name + " est prêt.";
      document.body.appendChild(ov);
      ov.addEventListener("click", function (ev) {
        var b = ev.target.closest("[data-act]"); var act = b && b.dataset.act;
        if (act === "close" || ev.target === ov) { ov.remove(); return; }
        if (act === "save") {
          if (navigator.canShare && navigator.canShare({ files: [file] })) navigator.share({ files: [file] }).catch(function () {});
          else window.location.href = url;
        }
      });
    }
    document.addEventListener("click", function (ev) {
      var a = ev.target.closest('a[href*="/export"]');
      if (!a || a.hasAttribute("data-apercu") || !mobile || !window.fetch || !window.File) return;
      ev.preventDefault();
      var url = a.href;
      a.classList.add("is-loading");
      fetch(url, { credentials: "same-origin" }).then(function (rep) {
        if (!rep.ok) throw new Error("HTTP " + rep.status);
        return rep.blob().then(function (blob) { return new File([blob], nomFichier(rep, url), { type: blob.type }); });
      }).then(function (file) {
        a.classList.remove("is-loading");
        if (navigator.canShare && navigator.canShare({ files: [file] })) {
          return navigator.share({ files: [file] }).catch(function (e) { if (!e || e.name !== "AbortError") secours(file, url); });
        }
        secours(file, url);
      }).catch(function () { a.classList.remove("is-loading"); window.location.href = url; });
    });
  })();
})();

// Thème clair / sombre : choix dans Plus et Mon compte, bascule rapide dans le rail (ordinateur)
(function () {
  function lire() { try { return localStorage.getItem("theme") || "auto"; } catch (e) { return "auto"; } }
  function appliquer(t) {
    try { localStorage.setItem("theme", t); } catch (e) {}
    var d = t === "sombre" || (t === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = d ? "sombre" : "clair";
    document.querySelectorAll("[data-theme-choix]").forEach(function (b) {
      b.setAttribute("aria-checked", b.dataset.themeChoix === t ? "true" : "false");
    });
  }
  function init() {
    appliquer(lire());
    document.addEventListener("click", function (ev) {
      var c = ev.target.closest("[data-theme-choix]");
      if (c) { appliquer(c.dataset.themeChoix); return; }
      if (ev.target.closest("[data-theme-bascule]")) {
        appliquer(document.documentElement.dataset.theme === "sombre" ? "clair" : "sombre");
      }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();

// Copier une image (JPG du serveur) dans le presse-papier : converti en PNG, seul format accepté partout
(function () {
  function enPng(url) {
    return fetch(url, { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error("http");
      return r.blob();
    }).then(function (blob) {
      return new Promise(function (ok, ko) {
        var img = new Image(), src = URL.createObjectURL(blob);
        img.onload = function () {
          var c = document.createElement("canvas");
          c.width = img.naturalWidth; c.height = img.naturalHeight;
          c.getContext("2d").drawImage(img, 0, 0);
          URL.revokeObjectURL(src);
          c.toBlob(function (b) { b ? ok(b) : ko(new Error("png")); }, "image/png");
        };
        img.onerror = ko;
        img.src = src;
      });
    });
  }
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-copier-image]");
    if (!b) return;
    var libelle = b.querySelector("[data-libelle]") || b, texte = libelle.textContent;
    function etat(t) { libelle.textContent = t; setTimeout(function () { libelle.textContent = texte; }, 2500); }
    if (!navigator.clipboard || !window.ClipboardItem) { etat("Copie impossible sur cet appareil"); return; }
    // L'élément est créé tout de suite (Safari exige le geste de l'utilisateur), l'image arrive ensuite.
    navigator.clipboard.write([new ClipboardItem({ "image/png": enPng(b.getAttribute("data-copier-image")) })])
      .then(function () { etat("Image copiée"); })
      .catch(function () { etat("Copie impossible"); });
  });
})();
