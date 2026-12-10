"""
Inspecciona a estrutura renderizada do portal Diário da República (diariodarepublica.pt)
usando Playwright com Microsoft Edge, sem recolha em massa.
"""

import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_DIR = Path(__file__).parent / "inspecao"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def inspecionar():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(
            user_agent="ESCE-IPS-Academic-Research-PoC/1.0 (130322017@estudantes.ips.pt)"
        )
        page = context.new_page()

        # Capturar respostas JSON de screenservices apenas para observar a estrutura de dados carregada
        json_logs = []

        def on_response(resp):
            ct = resp.headers.get("content-type", "")
            if "json" in ct.lower() and "diariodarepublica.pt" in resp.url:
                try:
                    txt = resp.text()
                    json_logs.append({
                        "url": resp.url,
                        "status": resp.status,
                        "len": len(txt),
                        "preview": txt[:800],
                    })
                except Exception:
                    pass

        page.on("response", on_response)

        # 1. Pagina de legislacao por data
        t0 = time.perf_counter()
        page.goto("https://diariodarepublica.pt/dr/legislacao-por-data", wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(2000)
        t_data = time.perf_counter() - t0

        (OUT_DIR / "legislacao_por_data.html").write_text(page.content(), encoding="utf-8")
        links = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => ({text: (e.innerText || '').trim().slice(0, 120), href: e.getAttribute('href')}))"
        )
        detalhe_links = [x for x in links if x["href"] and "/dr/detalhe/" in x["href"]]
        print(f"[legislacao-por-data] tempo={t_data:.2f}s | total_links={len(links)} | detalhe_links={len(detalhe_links)}")
        for item in detalhe_links[:10]:
            print("  ->", item)

        # Verificar inputs/filtros existentes na pagina
        inputs = page.eval_on_selector_all(
            "input, select, button",
            "els => els.map(e => ({tag: e.tagName, type: e.getAttribute('type'), id: e.id, cls: e.className, text: (e.innerText || e.value || '').trim().slice(0, 80), placeholder: e.getAttribute('placeholder')}))"
        )
        (OUT_DIR / "controles_legislacao_por_data.json").write_text(
            json.dumps(inputs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (OUT_DIR / "json_logs_data.json").write_text(
            json.dumps(json_logs, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # 2. Pagina de detalhe (escolher primeiro detalhe se existir, senao URL conhecida)
        target_detalhe = (
            "https://diariodarepublica.pt" + detalhe_links[0]["href"]
            if detalhe_links and detalhe_links[0]["href"].startswith("/")
            else (detalhe_links[0]["href"] if detalhe_links else "https://diariodarepublica.pt/dr/detalhe/decreto-lei/61-2025-913224267")
        )
        json_logs.clear()
        time.sleep(1.5)
        t1 = time.perf_counter()
        page.goto(target_detalhe, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(2000)
        t_det = time.perf_counter() - t1

        (OUT_DIR / "detalhe_exemplo.html").write_text(page.content(), encoding="utf-8")
        (OUT_DIR / "detalhe_exemplo_texto.txt").write_text(page.inner_text("body"), encoding="utf-8")
        (OUT_DIR / "json_logs_detalhe.json").write_text(
            json.dumps(json_logs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[detalhe] url={target_detalhe} | tempo={t_det:.2f}s | texto_len={len(page.inner_text('body'))}")

        browser.close()


if __name__ == "__main__":
    inspecionar()
