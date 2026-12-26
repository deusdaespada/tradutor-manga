"""Servidor do tradutor. Uso: python app.py → http://127.0.0.1:5000"""
import io
import json
import re
import uuid
import zipfile
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, abort, jsonify, request, send_file
from PIL import Image, ImageDraw, ImageFont

from pipeline import categories, detect, memory, ocr, render, translate, vision

ROOT = Path(__file__).parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
categories.FONT_DIR.mkdir(exist_ok=True)

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024


@app.before_request
def same_origin_only():
    """Impede que outro site aberto no navegador envie pedidos ao servidor local."""
    if request.method in ("POST", "DELETE") and request.headers.get("X-Tradutor") != "1":
        abort(403)


def page_dir(pid):
    if not re.fullmatch(r"[0-9a-f]{32}", pid):
        abort(404)
    d = DATA / pid
    if not d.is_dir():
        abort(404)
    return d


def load(pid):
    return json.loads((page_dir(pid) / "page.json").read_text("utf-8"))


def save(page):
    (DATA / page["id"] / "page.json").write_text(
        json.dumps(page, ensure_ascii=False, indent=1), "utf-8")


def original(pid):
    return cv2.imread(str(page_dir(pid) / "original.png"))


def redraw(page):
    image, warnings = render.render(original(page["id"]), page["regions"])
    image.save(DATA / page["id"] / "result.png")
    mem = memory.load(DATA, page["work"])
    for r in page["regions"]:
        r["render_warnings"] = warnings.get(r["id"], [])
        if r["apply"]:
            r["render_warnings"] += memory.violations(mem, r["text"], r["translation"])
        r["font_conf"] = 1.0 if categories.font_path(r["category"])[1] else 0.0
    save(page)
    return page


def read_region(image, r, source):
    r["text"], r["ocr_conf"] = ocr.recognize(image, r["text_box"], source)
    r["uncertain"] = not r["text"] or r["ocr_conf"] < ocr.UNCERTAIN_BELOW


def run_translation(page, only=None):
    """Traduz leituras confiáveis. Incertas só quando a pessoa pede pela região."""
    targets = [r for r in page["regions"] if r["text"] and (
        r["id"] in only if only is not None else not r["uncertain"])]
    mem = memory.load(DATA, page["work"])
    pending = []
    for r in targets:
        fixed = memory.correction(mem, r["text"])
        if fixed:  # reaproveita a correção manual, sem passar pelo modelo
            r.update(translation=fixed, trans_conf=1.0, apply=True)
        else:
            pending.append(r)
    items = [{"id": r["id"], "texto": r["text"], "categoria_visual": r["category"]}
             for r in pending]
    texts = [r["text"] for r in pending]
    previous = [{"original": h["original"], "traducao": h["translation"]}
                for h in mem["history"] if not h["key"].startswith(page["id"])][-25:]
    try:
        results, terms, engine, warning = translate.translate_page(
            items, page["source"], memory.relevant_terms(mem, texts), mem["context"], previous)
    except translate.TranslatorError as e:
        page["warning"] = " ".join(filter(None, [page.get("warning"), str(e)]))
        return
    page["engine"] = engine or page["engine"]
    page["warning"] = " ".join(filter(None, [page.get("warning"), warning])) or None
    for r in pending:
        res = results.get(r["id"])
        if not res:
            continue
        r["translation"], r["trans_conf"] = res["translation"], res["trans_conf"]
        r["apply"] = bool(res["translation"])
        r["manual_translation"] = False
        # o texto só corrige a categoria quando a IA visual não a analisou
        if (res["category"] and not r["manual_category"] and r.get("class_source") != "IA visual"
                and res["cat_conf"] > r["class_conf"]):
            r.update(category=res["category"], class_conf=res["cat_conf"], class_source="texto")
    memory.learn(mem, terms, texts)
    for r in targets:
        memory.remember(mem, f"{page['id']}:{r['id']}", r["text"], r["translation"], False
                        ) if not memory.correction(mem, r["text"]) else None
    memory.save(DATA, page["work"], mem)


def new_region(rid, base):
    return {"id": rid, "text": "", "translation": "", "ocr_conf": 0.0, "trans_conf": None,
            "uncertain": True, "apply": False, "manual_category": False,
            "class_source": "forma", "class_reason": "",
            "angle": 0, "font_size": None, "render_warnings": [], **base}


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/categories")
def api_categories():
    return jsonify(categories.catalog())


def font_state(rejected=()):
    return jsonify({"categories": categories.catalog(), "files": categories.font_files(),
                    "rejected": list(rejected)})


def font_file(name):
    if name not in categories.font_files():
        abort(404)
    return categories.FONT_DIR / name


@app.route("/api/fonts", methods=["GET", "POST"])
def api_fonts():
    rejected = []
    for f in request.files.getlist("fonts"):
        name = re.sub(r"[^\w.-]", "_", Path(f.filename).name)
        data = f.read()
        try:
            if not name.lower().endswith((".ttf", ".otf")):
                raise OSError
            ImageFont.truetype(io.BytesIO(data), 20)
        except OSError:
            rejected.append(f.filename)
            continue
        (categories.FONT_DIR / name).write_bytes(data)
    return font_state(rejected)


@app.delete("/api/fonts/<name>")
def api_delete_font(name):
    font_file(name).unlink()
    return font_state()


@app.get("/api/fonts/<name>/preview.png")
def api_preview(name):
    text = request.args.get("text", "")[:40] or "Ação! Você não vai fugir?"
    font = ImageFont.truetype(str(font_file(name)), 30)
    img = Image.new("RGB", (520, 56), "white")
    ImageDraw.Draw(img).text((10, 28), text, font=font, fill="black", anchor="lm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return send_file(buf, "image/png", max_age=0)


@app.post("/api/categories/<key>/font")
def api_assign(key):
    if key not in categories.CATEGORIES:
        abort(404)
    name = request.get_json().get("file", "")
    if name:
        font_file(name)
    categories.assign(key, name)
    return font_state()


@app.route("/api/memory/<work>", methods=["GET", "POST"])
def api_memory(work):
    mem = memory.load(DATA, work)
    if request.method == "POST":
        body = request.get_json()
        mem["context"] = str(body.get("context", ""))[:8000]
        mem["terms"] = [
            {"original": str(t["original"]).strip()[:80], "translation": str(t["translation"]).strip()[:80],
             "type": str(t.get("type", ""))[:30], "approved": bool(t.get("approved"))}
            for t in body.get("terms", []) if str(t.get("original", "")).strip()
            and str(t.get("translation", "")).strip()]
        memory.save(DATA, work, mem)
    return jsonify(mem)


@app.post("/api/pages/<pid>/redraw")
def api_redraw(pid):
    return jsonify(redraw(load(pid)))


@app.post("/api/pages")
def api_new_page():
    source = request.form.get("source", "en")
    if source not in ocr.LANGS:
        abort(400, "idioma inválido")
    file = request.files["image"]
    image = cv2.imdecode(np.frombuffer(file.read(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        abort(400, "imagem inválida")
    pid = uuid.uuid4().hex
    (DATA / pid).mkdir()
    cv2.imwrite(str(DATA / pid / "original.png"), image)
    rtl = request.form.get("rtl") == "1"
    found = detect.detect(image, ocr.tess_lang(source), rtl)
    page = {"id": pid, "name": Path(file.filename).stem, "source": source,
            "work": request.form.get("work", "geral"), "width": image.shape[1],
            "height": image.shape[0], "engine": None, "warning": None,
            "regions": [new_region(i, r) for i, r in enumerate(found)]}
    for r in page["regions"]:
        read_region(image, r, source)
    page["warning"] = vision.classify(image, page["regions"])
    run_translation(page)
    return jsonify(redraw(page))


@app.post("/api/pages/<pid>/regions")
def api_add_region(pid):
    """Região desenhada à mão, para o que a detecção não achou."""
    page = load(pid)
    x, y, w, h = [int(v) for v in request.get_json()["box"]]
    x, y = max(0, x), max(0, y)
    w, h = min(w, page["width"] - x), min(h, page["height"] - y)
    if w < 8 or h < 8:
        abort(400, "área pequena demais")
    rid = max([r["id"] for r in page["regions"]], default=-1) + 1
    r = new_region(rid, {"text_box": [x, y, w, h], "area_box": [x, y, w, h],
                         "line_height": min(h, 30), "category": "fala", "class_conf": 0.0})
    read_region(original(pid), r, page["source"])
    page["warning"] = vision.classify(original(pid), [r])
    page["regions"].append(r)
    if not r["uncertain"]:
        run_translation(page, only={rid})
    return jsonify(redraw(page))


@app.post("/api/pages/<pid>/regions/<int:rid>")
def api_edit_region(pid, rid):
    page = load(pid)
    r = next((r for r in page["regions"] if r["id"] == rid), None) or abort(404)
    body = request.get_json()
    if body.get("delete"):
        page["regions"].remove(r)
        return jsonify(redraw(page))
    if body.get("category") in categories.CATEGORIES and body["category"] != r["category"]:
        r.update(category=body["category"], class_conf=1.0, manual_category=True,
                 class_source="manual", class_reason="")
    if "text" in body and body["text"] != r["text"]:
        r.update(text=str(body["text"]), ocr_conf=1.0, uncertain=False)
    if "translation" in body and body["translation"] != r["translation"]:
        r.update(translation=str(body["translation"]), trans_conf=1.0,
                 apply=bool(str(body["translation"]).strip()),
                 manual_translation=True)
    if "apply" in body:
        r["apply"] = bool(body["apply"])
    r["angle"] = float(body.get("angle") or 0)
    r["font_size"] = max(6, min(300, int(body["font_size"]))) if body.get("font_size") else None
    page["warning"] = None
    if body.get("reclassify"):
        r["manual_category"] = False
        page["warning"] = vision.classify(original(pid), [r])
    manual = r.get("manual_translation")
    if manual and not body.get("retranslate"):
        mem = memory.load(DATA, page["work"])
        memory.remember(mem, f"{pid}:{rid}", r["text"], r["translation"], True)
        memory.save(DATA, page["work"], mem)
    if body.get("retranslate"):
        mem = memory.load(DATA, page["work"])  # pedir de novo descarta a correção antiga
        mem["history"] = [h for h in mem["history"] if h["original"] != r["text"]]
        memory.save(DATA, page["work"], mem)
        run_translation(page, only={rid})
    return jsonify(redraw(page))


@app.get("/api/pages/<pid>/<kind>.png")
def api_image(pid, kind):
    if kind not in ("original", "result"):
        abort(404)
    return send_file(page_dir(pid) / f"{kind}.png", max_age=0)


@app.get("/api/export")
def api_export():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i, pid in enumerate(request.args.get("ids", "").split(","), 1):
            z.write(page_dir(pid) / "result.png", f"{i:03d}.png")
    buf.seek(0)
    return send_file(buf, "application/zip", as_attachment=True,
                     download_name="capitulo_traduzido.zip")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
