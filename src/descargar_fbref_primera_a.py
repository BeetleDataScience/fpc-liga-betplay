#!/usr/bin/env python3
"""
Descarga las tablas de estadísticas de JUGADORES de la Primera A de Colombia
desde FBref (competencia 41), las limpia y las unifica en CSV.

Uso:
    python src/descargar_fbref_primera_a.py                      # 2024, 2025, 2026
    python src/descargar_fbref_primera_a.py --seasons 2025       # solo una temporada
    python src/descargar_fbref_primera_a.py --refresh            # ignora el caché y vuelve a descargar
    python src/descargar_fbref_primera_a.py --offline            # solo usa los HTML ya guardados en data/raw/

Requisitos:
    pip install pandas requests lxml

Salida:
    data/raw/        HTML crudo de cada página (caché; no se vuelve a descargar)
    data/processed/  jugadores_<año>.csv, arqueros_<año>.csv y los consolidados

Notas:
  * FBref limita las solicitudes (~10 por minuto). El script espera 7 s entre
    descargas y reutiliza el caché. Revisa los términos de uso de FBref.
  * Si FBref responde 403 (bloqueo), abre la página en tu navegador, guárdala
    como HTML con el nombre que el script indica en el mensaje, ponla en
    data/raw/ y vuelve a ejecutar: el script la leerá desde el caché.
"""
import argparse
import re
import sys
import time
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd
import requests

COMP_ID = 41
COMP_SLUG = "Primera-A-Stats"
BASE_URL = "https://fbref.com/en/comps"

# Categorías de jugadores de campo y de arqueros (cada una es una página distinta)
# Solo las que traen datos para la liga colombiana (probado con 2024). Descartadas por
# venir vacías: passing, passing_types, gca, possession, keepersadv.
CATEGORIAS_CAMPO = ["stats", "shooting", "defense", "misc", "playingtime"]
CATEGORIAS_ARQUEROS = ["keepers"]

PAUSA_SEGUNDOS = 7
RAW_DIR = Path("data/raw")
OUT_DIR = Path("data/processed")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
}

COLUMNAS_TEXTO = {"Player", "Nation", "Pos", "Squad", "Age", "Born", "fbref_id"}
COLUMNAS_CLAVE = ["fbref_id", "Squad"]

# Estado compartido: modo sin conexión, bloqueo detectado y páginas que faltan
OFFLINE = False
BLOQUEADO = False
PENDIENTES: dict[Path, str] = {}


# ---------------------------------------------------------------------------
# Descarga
# ---------------------------------------------------------------------------
def urls_candidatas(season: int, categoria: str) -> list[str]:
    urls = [f"{BASE_URL}/{COMP_ID}/{season}/{categoria}/{season}-{COMP_SLUG}"]
    if season == date.today().year:
        # La temporada en curso también vive en una URL sin año
        urls.append(f"{BASE_URL}/{COMP_ID}/{categoria}/{COMP_SLUG}")
    return urls


def descargar(session: requests.Session, url: str, archivo: Path, refresh: bool):
    """Devuelve el HTML (del caché o de la web) o None si no está disponible."""
    global BLOQUEADO
    if archivo.exists() and not refresh:
        return archivo.read_text(encoding="utf-8")

    PENDIENTES.setdefault(archivo, url)
    if OFFLINE or BLOQUEADO:
        return None

    for intento in range(1, 4):
        try:
            resp = session.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException as exc:
            print(f"    error de red ({exc}); reintento {intento}/3")
            time.sleep(PAUSA_SEGUNDOS * intento)
            continue

        if resp.status_code == 200:
            archivo.write_text(resp.text, encoding="utf-8")
            PENDIENTES.pop(archivo, None)
            time.sleep(PAUSA_SEGUNDOS)
            return resp.text
        if resp.status_code == 404:
            time.sleep(PAUSA_SEGUNDOS)
            return None
        if resp.status_code == 429:
            espera = int(resp.headers.get("Retry-After", 60))
            print(f"    429 (demasiadas solicitudes). Espero {espera} s...")
            time.sleep(espera)
            continue
        if resp.status_code == 403:
            BLOQUEADO = True
            print("    403: FBref bloqueó la descarga automática; no se intentan más descargas.")
            return None
        print(f"    HTTP {resp.status_code}; reintento {intento}/3")
        time.sleep(PAUSA_SEGUNDOS * intento)
    return None


# ---------------------------------------------------------------------------
# Limpieza
# ---------------------------------------------------------------------------
def aplanar_columnas(columnas) -> list[str]:
    """Convierte encabezados de dos niveles en nombres simples.
    'Per 90 Minutes' + 'Gls' -> 'Per 90 Minutes_Gls'; sin grupo -> 'Gls'."""
    nombres = []
    for col in columnas:
        if isinstance(col, tuple):
            arriba, abajo = str(col[0]), str(col[-1])
            nombres.append(abajo if arriba.startswith("Unnamed") else f"{arriba}_{abajo}")
        else:
            nombres.append(str(col))
    return nombres


def _texto(celda):
    return celda[0] if isinstance(celda, tuple) else celda


def _id_jugador(celda):
    if isinstance(celda, tuple) and celda[1]:
        m = re.search(r"/players/([0-9a-f]+)/", celda[1])
        if m:
            return m.group(1)
    return None


def parsear_tabla_jugadores(html: str):
    """Busca en la página la tabla de jugadores y la devuelve limpia."""
    # FBref deja algunas tablas dentro de comentarios HTML; los quitamos.
    html = html.replace("<!--", "").replace("-->", "")
    tablas = pd.read_html(StringIO(html), extract_links="body")

    for tabla in tablas:
        columnas = aplanar_columnas(tabla.columns)
        if "Player" not in columnas or len(tabla) < 20:
            continue
        df = tabla.copy()
        df.columns = columnas

        df["fbref_id"] = df["Player"].map(_id_jugador)
        for c in df.columns:
            if c != "fbref_id":
                df[c] = df[c].map(_texto)

        # Quita filas de encabezado repetidas y filas vacías
        df = df[df["Player"].notna() & (df["Player"] != "Player")]
        df = df.drop(columns=[c for c in ("Rk", "Matches") if c in df.columns])

        for c in df.columns:
            if c not in COLUMNAS_TEXTO:
                df[c] = pd.to_numeric(
                    df[c].astype("string").str.replace(",", "", regex=False),
                    errors="coerce",
                )
        return df.reset_index(drop=True)
    return None


def unir_categorias(marcos: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Une las categorías por (fbref_id, Squad), partiendo de 'stats' o la primera."""
    orden = list(marcos)
    base_nombre = "stats" if "stats" in marcos else "keepers" if "keepers" in marcos else orden[0]
    base = marcos[base_nombre]
    descriptivas = COLUMNAS_TEXTO - set(COLUMNAS_CLAVE)

    for nombre in orden:
        if nombre == base_nombre:
            continue
        extra = marcos[nombre]
        # Quita columnas ya presentes (minutos, tarjetas, etc.) y las descriptivas
        repetidas = [c for c in extra.columns if c in base.columns and c not in COLUMNAS_CLAVE]
        extra = extra.drop(columns=repetidas + [c for c in descriptivas if c in extra.columns],
                           errors="ignore")
        extra = extra.drop_duplicates(subset=COLUMNAS_CLAVE)
        base = base.merge(extra, on=COLUMNAS_CLAVE, how="left")
    return base


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------
def procesar_grupo(session, season, categorias, refresh) -> pd.DataFrame | None:
    marcos = {}
    for cat in categorias:
        archivo = RAW_DIR / f"{season}_{cat}.html"
        html = None
        for url in urls_candidatas(season, cat):
            print(f"  [{season}] {cat}: {'caché' if archivo.exists() and not refresh else url}")
            html = descargar(session, url, archivo, refresh)
            if html:
                break
        if not html:
            print(f"    ! sin datos para {cat} ({season}); se omite")
            continue
        df = parsear_tabla_jugadores(html)
        if df is None:
            print(f"    ! no encontré tabla de jugadores en {cat} ({season}); se omite")
            continue
        print(f"    {len(df)} filas, {df.shape[1]} columnas")
        marcos[cat] = df

    if not marcos:
        return None
    unido = unir_categorias(marcos)
    # FBref deja vacías muchas columnas avanzadas en la liga colombiana: se descartan
    vacias = [c for c in unido.columns[unido.isna().all()]]
    if vacias:
        print(f"    se descartan {len(vacias)} columnas sin datos")
    unido = unido.drop(columns=vacias)
    unido.insert(0, "temporada", season)
    return unido


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seasons", nargs="+", type=int, default=[2024, 2025, 2026])
    ap.add_argument("--refresh", action="store_true", help="vuelve a descargar aunque exista caché")
    ap.add_argument("--offline", action="store_true", help="no descarga nada; usa solo los HTML de data/raw/")
    args = ap.parse_args()
    global OFFLINE
    OFFLINE = args.offline

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    campo, arqueros = [], []
    for season in args.seasons:
        print(f"\n=== Temporada {season} ===")
        df_campo = procesar_grupo(session, season, CATEGORIAS_CAMPO, args.refresh)
        if df_campo is not None:
            df_campo.to_csv(OUT_DIR / f"jugadores_{season}.csv", index=False, encoding="utf-8-sig")
            campo.append(df_campo)

        df_arq = procesar_grupo(session, season, CATEGORIAS_ARQUEROS, args.refresh)
        if df_arq is not None:
            df_arq.to_csv(OUT_DIR / f"arqueros_{season}.csv", index=False, encoding="utf-8-sig")
            arqueros.append(df_arq)

    if campo:
        todo = pd.concat(campo, ignore_index=True)
        todo.to_csv(OUT_DIR / "jugadores_todas_las_temporadas.csv", index=False, encoding="utf-8-sig")
        print(f"\nJugadores: {len(todo)} filas, {todo['fbref_id'].nunique()} jugadores únicos, "
              f"{todo.shape[1]} columnas")
    if arqueros:
        todo = pd.concat(arqueros, ignore_index=True)
        todo.to_csv(OUT_DIR / "arqueros_todas_las_temporadas.csv", index=False, encoding="utf-8-sig")
        print(f"Arqueros: {len(todo)} filas")
    if PENDIENTES:
        lista = OUT_DIR.parent / "paginas_pendientes.txt"
        with open(lista, "w", encoding="utf-8") as f:
            for archivo, url in sorted(PENDIENTES.items()):
                f.write(f"{archivo.name}\t{url}\n")
        print(f"\nFaltan {len(PENDIENTES)} páginas. La lista (nombre de archivo y URL) está en {lista}.")
        print(f"Guárdalas desde el navegador como HTML en {RAW_DIR}/ con ese nombre "
              f"y ejecuta de nuevo con --offline.")
    if not campo and not arqueros:
        print("\nNo se obtuvo ningún dato.")
        sys.exit(1)


if __name__ == "__main__":
    main()
