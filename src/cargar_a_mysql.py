#!/usr/bin/env python3
"""
Carga a MySQL los CSV que genera descargar_fbref_primera_a.py.

Antes de ejecutarlo:
  1. Ejecuta sql/esquema_liga_colombiana.sql en DBeaver (crea la base y las tablas).
  2. Ten listos data/processed/jugadores_todas_las_temporadas.csv
     y data/processed/arqueros_todas_las_temporadas.csv.
  3. Instala los paquetes:   conda install sqlalchemy pymysql cryptography

Uso:
    python src/cargar_a_mysql.py                              # usuario root, localhost
    python src/cargar_a_mysql.py --usuario cristian --host 127.0.0.1 --puerto 3306
    python src/cargar_a_mysql.py --base liga_colombiana

La contraseña se pide por teclado (o se toma de la variable MYSQL_PWD).
Se puede ejecutar varias veces: actualiza lo existente y agrega lo nuevo, sin duplicar.
Todo se carga en una sola transacción: si algo falla, no queda nada a medias.
"""
import argparse
import os
import sys
import unicodedata
from datetime import date
from getpass import getpass
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

CSV_DIR = Path("data/processed")

# Columna del CSV  ->  columna de la tabla est_jugador
MAPA_CAMPO = {
    "Playing Time_MP": "partidos",
    "Playing Time_Starts": "titular",
    "Playing Time_Min": "minutos",
    "Playing Time_90s": "partidos_90",
    "Playing Time_Mn/MP": "min_por_partido",
    "Playing Time_Min%": "pct_minutos",
    "Starts_Mn/Start": "min_por_titularidad",
    "Starts_Compl": "partidos_completos",
    "Subs_Subs": "suplencias",
    "Subs_Mn/Sub": "min_por_suplencia",
    "Subs_unSub": "suplente_no_usado",
    "Performance_Gls": "goles",
    "Performance_Ast": "asistencias",
    "Performance_G+A": "goles_mas_asistencias",
    "Performance_G-PK": "goles_sin_penal",
    "Performance_PK": "penales_marcados",
    "Performance_PKatt": "penales_intentados",
    "Per 90 Minutes_Gls": "goles_90",
    "Per 90 Minutes_Ast": "asistencias_90",
    "Per 90 Minutes_G+A": "goles_mas_asistencias_90",
    "Per 90 Minutes_G-PK": "goles_sin_penal_90",
    "Per 90 Minutes_G+A-PK": "ga_sin_penal_90",
    "Performance_CrdY": "amarillas",
    "Performance_2CrdY": "doble_amarilla",
    "Performance_CrdR": "rojas",
    "Standard_Sh": "tiros",
    "Standard_SoT": "tiros_al_arco",
    "Standard_SoT%": "pct_tiros_al_arco",
    "Standard_Sh/90": "tiros_90",
    "Standard_SoT/90": "tiros_al_arco_90",
    "Standard_G/Sh": "goles_por_tiro",
    "Standard_G/SoT": "goles_por_tiro_al_arco",
    "Tackles_TklW": "entradas_ganadas",
    "Int": "intercepciones",
    "Performance_Fls": "faltas_cometidas",
    "Performance_Fld": "faltas_recibidas",
    "Performance_Off": "fueras_de_juego",
    "Performance_Crs": "centros",
    "Performance_OG": "autogoles",
    "Team Success_PPM": "ppm_equipo",
    "Team Success_onG": "goles_equipo_en_cancha",
    "Team Success_onGA": "goles_contra_en_cancha",
    "Team Success_+/-": "diferencia_en_cancha",
    "Team Success_+/-90": "diferencia_en_cancha_90",
    "Team Success_On-Off": "on_off",
}

# Columna del CSV  ->  columna de la tabla est_arquero
MAPA_ARQUERO = {
    "Playing Time_MP": "partidos",
    "Playing Time_Starts": "titular",
    "Playing Time_Min": "minutos",
    "Playing Time_90s": "partidos_90",
    "Performance_GA": "goles_recibidos",
    "Performance_GA90": "goles_recibidos_90",
    "Performance_SoTA": "tiros_al_arco_recibidos",
    "Performance_Saves": "atajadas",
    "Performance_Save%": "pct_atajadas",
    "Performance_W": "victorias",
    "Performance_D": "empates",
    "Performance_L": "derrotas",
    "Performance_CS": "vallas_invictas",
    "Performance_CS%": "pct_vallas_invictas",
    "Penalty Kicks_PKatt": "penales_enfrentados",
    "Penalty Kicks_PKA": "penales_convertidos_en_contra",
    "Penalty Kicks_PKsv": "penales_atajados",
    "Penalty Kicks_PKm": "penales_fallados_por_rival",
    "Penalty Kicks_Save%": "pct_penales_atajados",
}


# ---------------------------------------------------------------------------
# Preparación de datos
# ---------------------------------------------------------------------------
def normalizar(nombre) -> str:
    """'José Abad Cuenú' -> 'jose abad cuenu'"""
    s = unicodedata.normalize("NFKD", str(nombre)).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


def leer_csv(ruta: Path) -> pd.DataFrame:
    df = pd.read_csv(ruta, dtype={"fbref_id": str})
    sin_id = df["fbref_id"].isna().sum()
    if sin_id:
        print(f"  aviso: {sin_id} filas sin fbref_id en {ruta.name}; se omiten")
    df = df[df["fbref_id"].notna()]
    return df.drop_duplicates(subset=["fbref_id", "Squad", "temporada"])


def edad_entera(serie: pd.Series) -> pd.Series:
    """FBref a veces da la edad como '28-120' (años-días): se queda con los años."""
    return pd.to_numeric(serie.astype(str).str.split("-").str[0], errors="coerce")


def estadisticas(df: pd.DataFrame, mapa: dict) -> pd.DataFrame:
    """Columnas de estadísticas con nombres de la base, más la llave (fbref_id, equipo, anio)."""
    presentes = {orig: nuevo for orig, nuevo in mapa.items() if orig in df.columns}
    faltan = [orig for orig in mapa if orig not in df.columns]
    if faltan:
        print(f"  aviso: {len(faltan)} columnas esperadas no están en el CSV (quedan NULL): {faltan}")
    out = df[["fbref_id", "Squad", "temporada"] + list(presentes)].rename(columns=presentes)
    return out.rename(columns={"Squad": "equipo", "temporada": "anio"})


def preparar(campo: pd.DataFrame, arqueros: pd.DataFrame) -> dict:
    """Devuelve los DataFrames listos para insertar, sin tocar la base."""
    cols = ["fbref_id", "Player", "Nation", "Pos", "Squad", "Age", "Born", "temporada"]
    base = pd.concat([campo[cols], arqueros[cols]], ignore_index=True)
    base = base.drop_duplicates(subset=["fbref_id", "Squad", "temporada"])

    equipos = pd.DataFrame({"nombre": sorted(base["Squad"].dropna().unique())})

    jugadores = base.drop_duplicates(subset="fbref_id", keep="last").copy()
    jugadores = pd.DataFrame({
        "fbref_id": jugadores["fbref_id"],
        "nombre": jugadores["Player"],
        "nombre_normalizado": jugadores["Player"].map(normalizar),
        "nacionalidad": jugadores["Nation"].astype(str).str.split().str[-1].where(jugadores["Nation"].notna()),
        "anio_nacimiento": pd.to_numeric(jugadores["Born"], errors="coerce"),
    })

    participaciones = pd.DataFrame({
        "fbref_id": base["fbref_id"],
        "equipo": base["Squad"],
        "anio": base["temporada"].astype(int),
        "posicion": base["Pos"],
        "edad": edad_entera(base["Age"]),
    })

    anios = sorted(participaciones["anio"].unique())
    temporadas = pd.DataFrame({
        "anio": anios,
        "en_curso": [int(a == date.today().year) for a in anios],
    })

    est_j = estadisticas(campo, MAPA_CAMPO)
    est_j["anio"] = est_j["anio"].astype(int)
    est_a = estadisticas(arqueros, MAPA_ARQUERO)
    est_a["anio"] = est_a["anio"].astype(int)

    return {
        "temporadas": temporadas, "equipos": equipos, "jugadores": jugadores,
        "participaciones": participaciones, "est_jugador": est_j, "est_arquero": est_a,
    }


# ---------------------------------------------------------------------------
# Carga a MySQL
# ---------------------------------------------------------------------------
def convertir(valor):
    """Valores de pandas/numpy -> tipos que acepta el conector (NaN -> NULL)."""
    if valor is None or (not isinstance(valor, str) and pd.isna(valor)):
        return None
    if isinstance(valor, (np.integer,)):
        return int(valor)
    if isinstance(valor, (np.floating, float)):
        valor = float(valor)
        return int(valor) if valor.is_integer() else valor
    return valor


def registros(df: pd.DataFrame) -> list[dict]:
    return [{k: convertir(v) for k, v in fila.items()} for fila in df.to_dict("records")]


def upsert(conn, tabla: str, df: pd.DataFrame, claves: list[str]) -> int:
    """INSERT ... ON DUPLICATE KEY UPDATE: inserta lo nuevo y actualiza lo existente."""
    if df.empty:
        return 0
    cols = list(df.columns)
    valores = ", ".join(f":{c}" for c in cols)
    actualizar = [c for c in cols if c not in claves]
    if actualizar:
        sql = (f"INSERT INTO {tabla} ({', '.join(cols)}) VALUES ({valores}) "
               f"ON DUPLICATE KEY UPDATE " + ", ".join(f"{c} = VALUES({c})" for c in actualizar))
    else:
        sql = f"INSERT IGNORE INTO {tabla} ({', '.join(cols)}) VALUES ({valores})"
    conn.execute(text(sql), registros(df))
    return len(df)


def cargar(conn, datos: dict) -> None:
    upsert(conn, "temporadas", datos["temporadas"], ["anio"])
    upsert(conn, "equipos", datos["equipos"], ["nombre"])
    upsert(conn, "jugadores", datos["jugadores"], ["fbref_id"])

    equipos = dict(conn.execute(text("SELECT nombre, equipo_id FROM equipos")).all())
    jugadores = dict(conn.execute(text("SELECT fbref_id, jugador_id FROM jugadores")).all())

    part = datos["participaciones"].copy()
    part["jugador_id"] = part["fbref_id"].map(jugadores)
    part["equipo_id"] = part["equipo"].map(equipos)
    part = part[["jugador_id", "equipo_id", "anio", "posicion", "edad"]]
    upsert(conn, "participaciones", part, ["jugador_id", "equipo_id", "anio"])

    # ids de participación para enlazar las estadísticas
    ids = pd.read_sql(text(
        "SELECT p.participacion_id, j.fbref_id, e.nombre AS equipo, p.anio "
        "FROM participaciones p "
        "JOIN jugadores j ON j.jugador_id = p.jugador_id "
        "JOIN equipos e ON e.equipo_id = p.equipo_id"), conn)

    for tabla in ("est_jugador", "est_arquero"):
        est = datos[tabla].merge(ids, on=["fbref_id", "equipo", "anio"], how="left")
        sin_enlace = est["participacion_id"].isna().sum()
        if sin_enlace:
            print(f"  aviso: {sin_enlace} filas de {tabla} sin participación; se omiten")
        est = est[est["participacion_id"].notna()].drop(columns=["fbref_id", "equipo", "anio"])
        est["participacion_id"] = est["participacion_id"].astype(int)
        upsert(conn, tabla, est, ["participacion_id"])


def contar(conn) -> None:
    print("\nFilas en la base:")
    for tabla in ("temporadas", "equipos", "jugadores", "participaciones", "est_jugador", "est_arquero"):
        n = conn.execute(text(f"SELECT COUNT(*) FROM {tabla}")).scalar()
        print(f"  {tabla:<16} {n}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--puerto", type=int, default=3306)
    ap.add_argument("--usuario", default="root")
    ap.add_argument("--base", default="liga_colombiana")
    ap.add_argument("--jugadores", type=Path, default=CSV_DIR / "jugadores_todas_las_temporadas.csv")
    ap.add_argument("--arqueros", type=Path, default=CSV_DIR / "arqueros_todas_las_temporadas.csv")
    args = ap.parse_args()

    for ruta in (args.jugadores, args.arqueros):
        if not ruta.exists():
            sys.exit(f"No encuentro {ruta}. Ejecuta primero descargar_fbref_primera_a.py.")

    print("Leyendo CSV...")
    campo = leer_csv(args.jugadores)
    arqueros = leer_csv(args.arqueros)
    print(f"  jugadores de campo: {len(campo)} filas; arqueros: {len(arqueros)} filas")
    datos = preparar(campo, arqueros)

    clave = os.environ.get("MYSQL_PWD") or getpass(f"Contraseña de MySQL para {args.usuario}: ")
    url = URL.create("mysql+pymysql", username=args.usuario, password=clave, host=args.host,
                     port=args.puerto, database=args.base, query={"charset": "utf8mb4"})
    engine = create_engine(url)

    print("Cargando a MySQL...")
    with engine.begin() as conn:      # una sola transacción
        cargar(conn, datos)
        contar(conn)
    print("\nListo.")


if __name__ == "__main__":
    main()
