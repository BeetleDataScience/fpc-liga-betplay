#!/usr/bin/env python3
"""
Revisión general de calidad de los datos descargados de FBref (Primera A de Colombia).

Lee los CSV de data/processed/ (y, si existen, los HTML de data/raw/) y genera un informe:
  1. Resumen por temporada (filas, jugadores, equipos, jugadores en más de un equipo)
  2. Valores vacíos por columna
  3. Duplicados y consistencia de identificadores
  4. Coherencia interna de las cifras (goles, tiros, minutos, edad...)
  5. Equipos y plantillas
  6. Posiciones y nacionalidades
  7. Distribución de minutos
  8. Arqueros
  9. Jugadores que están en 'playingtime' pero no en 'stats' (lee los HTML crudos)
  10. Valores más altos (para detectar datos raros)

Uso (en la carpeta del proyecto):
    python src/revisar_datos.py

Salida: se muestra en pantalla y se guarda en data/revision/
    informe_revision.txt   el informe completo
    hallazgos.csv          una fila por cada problema encontrado, para revisarlos uno a uno
    faltantes_en_stats.csv jugadores que están en playingtime y no en stats (si hay HTML crudos)

No modifica ningún dato. Solo requiere pandas.
"""
import argparse
import sys
from io import StringIO
from pathlib import Path

import pandas as pd

CSV_DIR = Path("data/processed")
RAW_DIR = Path("data/raw")
OUT_DIR = Path("data/revision")

HALLAZGOS: list[dict] = []
LINEAS: list[str] = []


def p(texto: str = "") -> None:
    print(texto)
    LINEAS.append(texto)


def titulo(texto: str) -> None:
    p()
    p("=" * 78)
    p(texto)
    p("=" * 78)


def hallazgo(nivel: str, seccion: str, detalle: str, filas: int = 0) -> None:
    """nivel: ERROR (dato imposible), AVISO (conviene revisar), INFO."""
    HALLAZGOS.append({"nivel": nivel, "seccion": seccion, "detalle": detalle, "filas": filas})
    p(f"  [{nivel}] {detalle}" + (f"  ({filas} filas)" if filas else ""))


def ejemplos(df: pd.DataFrame, cols: list[str], n: int = 5) -> None:
    cols = [c for c in cols if c in df.columns]
    if len(df):
        for linea in df[cols].head(n).to_string(index=False).splitlines():
            p("      " + linea)
        if len(df) > n:
            p(f"      ... y {len(df) - n} más")


def col(df: pd.DataFrame, nombre: str):
    return pd.to_numeric(df[nombre], errors="coerce") if nombre in df.columns else None


# ---------------------------------------------------------------------------
def resumen(df: pd.DataFrame) -> None:
    titulo("1. RESUMEN POR TEMPORADA (jugadores de campo)")
    filas = []
    for t, g in df.groupby("temporada"):
        por_jug = g.groupby("fbref_id")["Squad"].nunique()
        filas.append({"temporada": t, "filas": len(g), "jugadores": g["fbref_id"].nunique(),
                      "equipos": g["Squad"].nunique(), "en_2+_equipos": int((por_jug > 1).sum())})
    p(pd.DataFrame(filas).to_string(index=False))
    p(f"\n  Total: {len(df)} filas, {df['fbref_id'].nunique()} jugadores distintos, "
      f"{df.shape[1]} columnas.")
    # Continuidad de jugadores entre temporadas
    ids = {t: set(g["fbref_id"]) for t, g in df.groupby("temporada")}
    temps = sorted(ids)
    for a, b in zip(temps, temps[1:]):
        comunes = len(ids[a] & ids[b])
        p(f"  Jugadores presentes en {a} y {b}: {comunes} "
          f"({comunes / max(len(ids[a]), 1):.0%} de los de {a})")
        if len(ids[a]) and comunes / len(ids[a]) < 0.35:
            hallazgo("AVISO", "resumen", f"Pocos jugadores repiten entre {a} y {b}; "
                     f"revisa que los IDs sean estables")


def vacios(df: pd.DataFrame) -> None:
    titulo("2. VALORES VACÍOS POR COLUMNA")
    nulos = (df.isna().mean() * 100).round(1)
    tabla = nulos[nulos > 0].sort_values(ascending=False)
    if tabla.empty:
        p("  Ninguna columna tiene valores vacíos.")
    else:
        p(tabla.to_string(header=False))
        for c, pct in tabla.items():
            if pct >= 50:
                hallazgo("AVISO", "vacíos", f"La columna '{c}' está vacía en {pct}% de las filas")
    # Vacíos por temporada: una columna que existe en un año y no en otro
    cols_num = df.select_dtypes("number").columns
    por_temp = df.groupby("temporada")[list(cols_num)].apply(lambda g: g.isna().mean())
    raras = [c for c in por_temp.columns if (por_temp[c] > 0.95).any() and (por_temp[c] < 0.05).any()]
    for c in raras:
        hallazgo("AVISO", "vacíos", f"'{c}' viene completa en unas temporadas y vacía en otras")
    constantes = [c for c in df.columns if df[c].nunique(dropna=True) <= 1 and c != "temporada"]
    for c in constantes:
        hallazgo("INFO", "vacíos", f"'{c}' tiene un único valor; no aporta información")


def duplicados(df: pd.DataFrame) -> None:
    titulo("3. DUPLICADOS E IDENTIFICADORES")
    sin_id = df[df["fbref_id"].isna()]
    if len(sin_id):
        hallazgo("ERROR", "ids", "Filas sin fbref_id (no se podrán cargar a MySQL)", len(sin_id))
        ejemplos(sin_id, ["temporada", "Player", "Squad"])
    dup = df[df.duplicated(["fbref_id", "Squad", "temporada"], keep=False)]
    if len(dup):
        hallazgo("ERROR", "ids", "Mismo jugador, equipo y temporada repetido", len(dup))
        ejemplos(dup.sort_values(["fbref_id", "temporada"]), ["temporada", "Player", "Squad", "Playing Time_Min"])
    else:
        p("  Sin filas duplicadas por jugador + equipo + temporada.")
    nombres = df.groupby("fbref_id")["Player"].nunique()
    raros = nombres[nombres > 1].index
    if len(raros):
        hallazgo("AVISO", "ids", "Un mismo ID aparece con nombres escritos distinto", len(raros))
        ejemplos(df[df["fbref_id"].isin(raros)].drop_duplicates(["fbref_id", "Player"])
                 .sort_values("fbref_id"), ["fbref_id", "Player", "temporada"], 8)
    ids = df.dropna(subset=["fbref_id"]).groupby("Player")["fbref_id"].nunique()
    homonimos = ids[ids > 1].index
    if len(homonimos):
        hallazgo("INFO", "ids", f"{len(homonimos)} nombres corresponden a más de un ID (homónimos). "
                 "Por eso se cruza por ID y no por nombre.")
        ejemplos(df[df["Player"].isin(homonimos)].drop_duplicates(["Player", "fbref_id"])
                 .sort_values("Player"), ["Player", "fbref_id", "Squad", "Born", "temporada"], 6)
    # Mismo jugador con distinta fecha de nacimiento
    nac = df.groupby("fbref_id")["Born"].nunique()
    if (nac > 1).any():
        hallazgo("AVISO", "ids", "Un mismo ID con años de nacimiento distintos", int((nac > 1).sum()))


def coherencia(df: pd.DataFrame) -> None:
    titulo("4. COHERENCIA INTERNA DE LAS CIFRAS")

    def chequear(nombre, mascara, cols, nivel="ERROR"):
        malas = df[mascara.fillna(False)]
        if len(malas):
            hallazgo(nivel, "coherencia", nombre, len(malas))
            ejemplos(malas, ["temporada", "Player", "Squad"] + cols)
        else:
            p(f"  OK: {nombre.lower()[0] + nombre[1:]} (sin problemas)")

    g = {c: col(df, c) for c in df.columns if df[c].dtype != object}
    def v(n): return g.get(n)

    if v("Playing Time_Min") is not None:
        chequear("Minutos negativos", v("Playing Time_Min") < 0, ["Playing Time_Min"])
        if v("Playing Time_MP") is not None:
            chequear("Más de 100 minutos por partido jugado",
                     v("Playing Time_Min") > v("Playing Time_MP") * 100, ["Playing Time_MP", "Playing Time_Min"], "AVISO")
            chequear("Minutos > 0 con 0 partidos",
                     (v("Playing Time_Min") > 0) & (v("Playing Time_MP") == 0), ["Playing Time_MP", "Playing Time_Min"])
        if v("Playing Time_90s") is not None:
            dif = (v("Playing Time_Min") / 90 - v("Playing Time_90s")).abs()
            chequear("Minutos/90 distinto de '90s' en más de 0,5", dif > 0.5,
                     ["Playing Time_Min", "Playing Time_90s"], "AVISO")
        if v("Playing Time_Starts") is not None and v("Playing Time_MP") is not None:
            chequear("Más titularidades que partidos", v("Playing Time_Starts") > v("Playing Time_MP"),
                     ["Playing Time_MP", "Playing Time_Starts"])
    if v("Performance_Gls") is not None:
        if v("Performance_Ast") is not None and v("Performance_G+A") is not None:
            chequear("Goles + asistencias no suma 'G+A'",
                     (v("Performance_Gls") + v("Performance_Ast") - v("Performance_G+A")).abs() > 0.01,
                     ["Performance_Gls", "Performance_Ast", "Performance_G+A"])
        if v("Performance_G-PK") is not None and v("Performance_PK") is not None:
            chequear("Goles - penales no coincide con 'G-PK'",
                     (v("Performance_Gls") - v("Performance_PK") - v("Performance_G-PK")).abs() > 0.01,
                     ["Performance_Gls", "Performance_PK", "Performance_G-PK"])
        if v("Performance_PK") is not None and v("Performance_PKatt") is not None:
            chequear("Más penales marcados que intentados", v("Performance_PK") > v("Performance_PKatt"),
                     ["Performance_PK", "Performance_PKatt"])
        if v("Standard_Sh") is not None:
            chequear("Más goles que tiros", v("Performance_Gls") > v("Standard_Sh"),
                     ["Performance_Gls", "Standard_Sh"], "AVISO")
    if v("Standard_Sh") is not None and v("Standard_SoT") is not None:
        chequear("Más tiros al arco que tiros", v("Standard_SoT") > v("Standard_Sh"), ["Standard_Sh", "Standard_SoT"])
    if v("Playing Time_Min%") is not None:
        chequear("Porcentaje de minutos fuera de 0-100", (v("Playing Time_Min%") < 0) | (v("Playing Time_Min%") > 100),
                 ["Playing Time_Min%"])
    if v("Age") is None and "Age" in df.columns:
        edad = pd.to_numeric(df["Age"].astype(str).str.split("-").str[0], errors="coerce")
    else:
        edad = v("Age")
    if edad is not None:
        chequear("Edad fuera de 15-45 años", (edad < 15) | (edad > 45), ["Age", "Born"], "AVISO")
        if v("Born") is not None:
            calc = df["temporada"].astype(int) - v("Born")
            chequear("Edad distinta de (temporada - año de nacimiento) en más de 1 año", (calc - edad).abs() > 1,
                     ["Age", "Born"], "AVISO")
    # Columnas que FBref repite en varias tablas: deben coincidir
    pares = [("Performance_Gls", "Standard_Gls"), ("Ast", "Performance_Ast"), ("Int", "Performance_Int"),
             ("Tackles_TklW", "Performance_TklW"), ("90s", "Playing Time_90s"), ("Performance_PK", "Standard_PK"),
             ("Performance_PKatt", "Standard_PKatt")]
    for a, b in pares:
        if v(a) is not None and v(b) is not None:
            chequear(f"'{a}' y '{b}' deberían ser iguales", (v(a) - v(b)).abs() > 0.01, [a, b], "AVISO")


def equipos(df: pd.DataFrame) -> None:
    titulo("5. EQUIPOS Y PLANTILLAS")
    tabla = df.groupby(["Squad", "temporada"]).size().unstack(fill_value=0)
    p(tabla.to_string())
    for t in tabla.columns:
        n = (tabla[t] > 0).sum()
        if n not in range(15, 25):
            hallazgo("AVISO", "equipos", f"La temporada {t} tiene {n} equipos (se esperaban ~20)")
    # Equipos que aparecen en una sola temporada (ascensos, descensos o nombres distintos)
    una = tabla[(tabla > 0).sum(axis=1) == 1]
    if len(una):
        p("\n  Equipos que figuran en una sola temporada (¿ascenso/descenso o cambio de nombre?):")
        for eq, fila in una.iterrows():
            p(f"    - {eq} ({fila[fila > 0].index[0]})")
    # Plantillas anormales (en jugadores con al menos 1 minuto)
    jug = df[col(df, "Playing Time_Min") > 0] if "Playing Time_Min" in df.columns else df
    pl = jug.groupby(["Squad", "temporada"]).size()
    for (eq, t), n in pl.items():
        if n < 18 or n > 50:
            hallazgo("AVISO", "equipos", f"{eq} {t}: {n} jugadores con minutos (plantilla inusual)")


def posiciones(df: pd.DataFrame) -> None:
    titulo("6. POSICIONES Y NACIONALIDADES")
    p(df["Pos"].value_counts(dropna=False).to_string())
    vacias = df["Pos"].isna().sum()
    if vacias:
        hallazgo("AVISO", "posiciones", "Jugadores sin posición", int(vacias))
    pos_princ = df["Pos"].astype(str).str.split(",").str[0].str.strip()
    desconocidas = sorted(set(pos_princ) - {"GK", "DF", "MF", "FW", "nan"})
    if desconocidas:
        hallazgo("AVISO", "posiciones", f"Posiciones principales no reconocidas por el ranking: {desconocidas}")
    # Un mismo jugador con distinta posición entre temporadas
    cambios = df.assign(pp=pos_princ).groupby("fbref_id")["pp"].nunique()
    p(f"\n  Jugadores cuya posición principal cambia entre temporadas: {int((cambios > 1).sum())}")
    p("\n  Nacionalidades (las 8 más frecuentes):")
    p(df["Nation"].astype(str).str.split().str[-1].value_counts().head(8).to_string())
    ext = (df["Nation"].astype(str).str.split().str[-1] != "COL").mean()
    p(f"\n  Extranjeros: {ext:.1%} de las filas")


def minutos(df: pd.DataFrame) -> None:
    titulo("7. DISTRIBUCIÓN DE MINUTOS")
    if "Playing Time_Min" not in df.columns:
        p("  No hay columna de minutos.")
        return
    m = col(df, "Playing Time_Min")
    rangos = pd.cut(m, [-1, 0, 89, 449, 899, 1799, 10000],
                    labels=["0", "1-89", "90-449", "450-899", "900-1799", "1800+"])
    tabla = pd.crosstab(rangos, df["temporada"])
    p(tabla.to_string())
    for t in sorted(df["temporada"].unique()):
        n = ((m >= 900) & (df["temporada"] == t)).sum()
        p(f"  {t}: {n} jugadores con 900+ minutos (elegibles para el ranking con el valor por defecto)")
        if n < 100:
            hallazgo("AVISO", "minutos", f"Solo {n} jugadores con 900+ minutos en {t}"
                     + (" (temporada en curso)" if t == df["temporada"].max() else ""))


def arqueros(df: pd.DataFrame, ar: pd.DataFrame) -> None:
    titulo("8. ARQUEROS")
    p(ar.groupby("temporada").agg(filas=("fbref_id", "size"), arqueros=("fbref_id", "nunique")).to_string())
    gk_campo = df[df["Pos"].astype(str).str.contains("GK")]
    en_campo_no_arq = gk_campo[~gk_campo.set_index(["fbref_id", "temporada"]).index.isin(
        ar.set_index(["fbref_id", "temporada"]).index)]
    if len(en_campo_no_arq):
        hallazgo("AVISO", "arqueros", "Jugadores con posición GK en 'stats' que no están en la tabla de arqueros",
                 len(en_campo_no_arq))
        ejemplos(en_campo_no_arq, ["temporada", "Player", "Squad", "Playing Time_Min"])
    arq_no_gk = ar[~ar.set_index(["fbref_id", "temporada"]).index.isin(
        gk_campo.set_index(["fbref_id", "temporada"]).index)]
    if len(arq_no_gk):
        hallazgo("INFO", "arqueros", "Arqueros que no figuran como GK en la tabla de jugadores de campo "
                 "(puede ser jugar de arquero sin ser titular de posición)", len(arq_no_gk))
    ga, sota, sv = col(ar, "Performance_GA"), col(ar, "Performance_SoTA"), col(ar, "Performance_Saves")
    if ga is not None and sota is not None:
        malas = ar[(ga > sota).fillna(False)]
        if len(malas):
            hallazgo("ERROR", "arqueros", "Más goles recibidos que tiros al arco", len(malas))
            ejemplos(malas, ["temporada", "Player", "Performance_GA", "Performance_SoTA"])
    w, d, l, mp = (col(ar, c) for c in ("Performance_W", "Performance_D", "Performance_L", "Playing Time_Starts"))
    if all(x is not None for x in (w, d, l, mp)):
        malas = ar[((w + d + l) > (mp + 0.01)).fillna(False)]
        if len(malas):
            hallazgo("AVISO", "arqueros", "V+E+D mayor que las titularidades", len(malas))
            ejemplos(malas, ["temporada", "Player", "Performance_W", "Performance_D", "Performance_L", "Playing Time_Starts"])
    cs, mpg = col(ar, "Performance_CS"), col(ar, "Playing Time_MP")
    if cs is not None and mpg is not None:
        malas = ar[(cs > mpg).fillna(False)]
        if len(malas):
            hallazgo("ERROR", "arqueros", "Más vallas invictas que partidos", len(malas))
    dup = ar[ar.duplicated(["fbref_id", "Squad", "temporada"], keep=False)]
    if len(dup):
        hallazgo("ERROR", "arqueros", "Arqueros duplicados por equipo y temporada", len(dup))


def faltantes_playingtime() -> pd.DataFrame | None:
    titulo("9. JUGADORES EN 'playingtime' QUE NO ESTÁN EN 'stats'")
    if not RAW_DIR.exists():
        p("  No existe data/raw/; se omite esta sección.")
        return None
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from descargar_fbref_primera_a import parsear_tabla_jugadores
    except Exception as exc:                      # noqa: BLE001
        p(f"  No pude importar descargar_fbref_primera_a.py ({exc}); se omite esta sección.")
        return None
    todos = []
    for pt in sorted(RAW_DIR.glob("*_playingtime.html")):
        anio = pt.name.split("_")[0]
        st = RAW_DIR / f"{anio}_stats.html"
        if not st.exists():
            continue
        a = parsear_tabla_jugadores(pt.read_text(encoding="utf-8"))
        b = parsear_tabla_jugadores(st.read_text(encoding="utf-8"))
        if a is None or b is None:
            continue
        llave = lambda d: set(zip(d["fbref_id"], d["Squad"]))                  # noqa: E731
        faltan = a[[k not in llave(b) for k in zip(a["fbref_id"], a["Squad"])]].copy()
        faltan.insert(0, "temporada", anio)
        p(f"  {anio}: playingtime {len(a)} filas, stats {len(b)} filas, solo en playingtime: {len(faltan)}")
        if len(faltan):
            mins = col(faltan, "Playing Time_Min")
            if mins is not None:
                p(f"        de esos, con 1+ minutos: {int((mins > 0).sum())}; con 90+ minutos: {int((mins >= 90).sum())}")
                if (mins >= 90).any():
                    hallazgo("AVISO", "faltantes", f"{anio}: jugadores con 90+ minutos que 'stats' no trae",
                             int((mins >= 90).sum()))
                faltan = faltan.assign(_m=mins).sort_values("_m", ascending=False).drop(columns="_m")
            ejemplos(faltan, ["Player", "Squad", "Pos", "Playing Time_MP", "Playing Time_Min"], 6)
        todos.append(faltan)
    return pd.concat(todos, ignore_index=True) if todos else None


def maximos(df: pd.DataFrame) -> None:
    titulo("10. VALORES MÁS ALTOS (para detectar datos raros)")
    for c, etiqueta in (("Playing Time_Min", "minutos"), ("Performance_Gls", "goles"),
                        ("Performance_Ast", "asistencias"), ("Standard_Sh", "tiros"),
                        ("Performance_CrdY", "amarillas"), ("Performance_Fls", "faltas cometidas")):
        if c in df.columns:
            p(f"\n  Top 5 en {etiqueta}:")
            ejemplos(df.assign(**{c: col(df, c)}).sort_values(c, ascending=False),
                     ["temporada", "Player", "Squad", c], 5)


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jugadores", type=Path, default=CSV_DIR / "jugadores_todas_las_temporadas.csv")
    ap.add_argument("--arqueros", type=Path, default=CSV_DIR / "arqueros_todas_las_temporadas.csv")
    args = ap.parse_args()
    for ruta in (args.jugadores, args.arqueros):
        if not ruta.exists():
            sys.exit(f"No encuentro {ruta}. Ejecuta primero descargar_fbref_primera_a.py --offline.")

    df = pd.read_csv(args.jugadores, dtype={"fbref_id": str})
    ar = pd.read_csv(args.arqueros, dtype={"fbref_id": str})
    p(f"Revisión de datos: {len(df)} filas de jugadores de campo y {len(ar)} de arqueros.")

    resumen(df)
    vacios(df)
    duplicados(df)
    coherencia(df)
    equipos(df)
    posiciones(df)
    minutos(df)
    arqueros(df, ar)
    faltan = faltantes_playingtime()
    maximos(df)

    titulo("RESUMEN DE HALLAZGOS")
    h = pd.DataFrame(HALLAZGOS)
    if h.empty:
        p("  No se encontró ningún problema.")
    else:
        p(h["nivel"].value_counts().to_string())
        p("\n  Los de nivel ERROR son datos imposibles o que romperían la carga; "
          "los AVISO conviene mirarlos; los INFO son solo contexto.")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "informe_revision.txt").write_text("\n".join(LINEAS), encoding="utf-8")
    h.to_csv(OUT_DIR / "hallazgos.csv", index=False, encoding="utf-8-sig")
    if faltan is not None and len(faltan):
        faltan.to_csv(OUT_DIR / "faltantes_en_stats.csv", index=False, encoding="utf-8-sig")
    print(f"\nGuardado en {OUT_DIR}/ (informe_revision.txt y hallazgos.csv)")


if __name__ == "__main__":
    main()
