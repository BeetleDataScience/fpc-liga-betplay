#!/usr/bin/env python3
"""
Ranking de jugadores por posición y perfil, a partir de la base liga_colombiana (MySQL).

Cómo funciona:
  1. Toma a los jugadores de una posición que superen un mínimo de minutos.
  2. Calcula sus métricas por 90 minutos y las estandariza frente a los demás jugadores de esa
     posición (puntaje z: cuántas desviaciones estándar por encima o por debajo del promedio).
  3. Combina esos puntajes z con los pesos del PERFIL elegido (ver PERFILES, más abajo) y los lleva
     a una escala donde 50 = promedio del grupo y cada 10 puntos = una desviación estándar.
     A diferencia de un ranking por percentiles, esta escala conserva las distancias: jugadores casi
     iguales quedan con puntajes casi iguales, y un jugador muy destacado se nota.
  4. Muestra los mejores y guarda un CSV por posición y perfil en data/ranking/.

Criterios de diseño:
  * Pesan sobre todo las características individuales (producción, tiros, entradas, intercepciones,
    faltas, tarjetas). Las métricas que dependen del equipo (los pesos de EQUIPO_DEPENDIENTES) pesan
    poco, y el script imprime qué porcentaje del puntaje representan en cada perfil.
  * Cada posición tiene varios perfiles con pesos distintos (por ejemplo DF: general, central,
    lateral). El perfil no clasifica a los jugadores: solo cambia qué se valora.
  * La edad NO es un filtro por defecto. Existen --edad-min y --edad-max solo como opción.

Uso:
    python src/ranking_fichajes.py --usuario analista        # 2024+2025+2026 sumados, mín. 2700 min, perfil "general"
    python src/ranking_fichajes.py --usuario analista --posicion DF --perfil lateral
    python src/ranking_fichajes.py --usuario analista --posicion MF --perfil todos
    python src/ranking_fichajes.py --usuario analista --top 30
    python src/ranking_fichajes.py --usuario analista --posicion FW --edad-max 23     # filtro de edad opcional

Por defecto se suman las tres temporadas (2024, 2025 y 2026) en un solo cálculo y se exige un mínimo de
2700 minutos en total (unos 30 partidos completos). Ambos valores se pueden cambiar con --anios y --min-minutos.

Requisitos:  conda install sqlalchemy pymysql cryptography   (los mismos del cargador)
La contraseña se pide por teclado (o se toma de la variable MYSQL_PWD).
"""
import argparse
import os
from getpass import getpass
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import URL

SALIDA = Path("data/ranking")

# ---------------------------------------------------------------------------
# PERFILES: posición -> perfil -> {métrica: (peso, "alta" o "baja")}
#   "alta": mientras más, mejor.   "baja": mientras menos, mejor (ej. tarjetas).
# Las métricas terminadas en _90 son por 90 minutos. Edita pesos, agrega o quita métricas
# y crea perfiles nuevos libremente: el script los toma solos.
#
# Limitación de los datos: FBref no trae pases, duelos aéreos, despejes ni posesión para la
# liga colombiana, así que los perfiles se basan en lo que sí hay.
# ---------------------------------------------------------------------------
PERFILES = {
    "FW": {
        "general": {
            "goles_sin_penal_90": (3.0, "alta"),
            "tiros_al_arco_90": (2.0, "alta"),
            "asistencias_90": (1.5, "alta"),
            "goles_por_tiro": (1.0, "alta"),
            "faltas_recibidas_90": (0.5, "alta"),
            "amarillas_90": (0.5, "baja"),
        },
        "goleador": {                       # definidor, área
            "goles_sin_penal_90": (4.0, "alta"),
            "tiros_al_arco_90": (1.5, "alta"),
            "goles_por_tiro": (1.5, "alta"),
            "tiros_90": (0.5, "alta"),
            "pct_tiros_al_arco": (1.0, "alta"),
            "asistencias_90": (0.5, "alta"),
            "amarillas_90": (0.5, "baja"),
        },
        "extremo": {                        # desborde y creación desde la banda
            "asistencias_90": (3.0, "alta"),
            "faltas_recibidas_90": (2.0, "alta"),
            "centros_90": (2.5, "alta"),
            "goles_sin_penal_90": (0.5, "alta"),
            "tiros_al_arco_90": (1.0, "alta"),
            "amarillas_90": (0.5, "baja"),
        },
    },
    "MF": {
        "general": {
            "asistencias_90": (1.5, "alta"),
            "entradas_ganadas_90": (1.5, "alta"),
            "intercepciones_90": (1.5, "alta"),
            "goles_sin_penal_90": (1.0, "alta"),
            "faltas_recibidas_90": (1.0, "alta"),
            "tiros_al_arco_90": (0.5, "alta"),
            "centros_90": (0.5, "alta"),
            "faltas_cometidas_90": (0.5, "baja"),
            "amarillas_90": (0.5, "baja"),
            "on_off": (1.0, "alta"),
        },
        "contencion": {                     # recuperación y disciplina
            "entradas_ganadas_90": (3.5, "alta"),
            "intercepciones_90": (3.5, "alta"),
            "faltas_cometidas_90": (0.5, "baja"),
            "amarillas_90": (0.5, "baja"),
            "faltas_recibidas_90": (0.5, "alta"),
            "asistencias_90": (0.5, "alta"),
            "on_off": (1.0, "alta"),
        },
        "creativo": {                       # llegada y último pase
            "asistencias_90": (3.0, "alta"),
            "goles_sin_penal_90": (2.0, "alta"),
            "tiros_al_arco_90": (1.5, "alta"),
            "faltas_recibidas_90": (1.5, "alta"),
            "centros_90": (0.5, "alta"),
            "entradas_ganadas_90": (0.5, "alta"),
            "amarillas_90": (0.5, "baja"),
            "on_off": (1.0, "alta"),
        },
    },
    "DF": {
        "general": {
            "entradas_ganadas_90": (2.0, "alta"),
            "intercepciones_90": (2.0, "alta"),
            "faltas_cometidas_90": (1.0, "baja"),
            "amarillas_90": (1.0, "baja"),
            "centros_90": (0.5, "alta"),
            "asistencias_90": (0.5, "alta"),
            "goles_sin_penal_90": (0.5, "alta"),
            "on_off": (1.0, "alta"),
        },
        "central": {                        # recuperar y no cometer faltas
            "intercepciones_90": (3.0, "alta"),
            "entradas_ganadas_90": (3.0, "alta"),
            "faltas_cometidas_90": (1.0, "baja"),
            "amarillas_90": (1.0, "baja"),
            "goles_sin_penal_90": (0.5, "alta"),
            "on_off": (1.0, "alta"),
            "centros_90": (0.0, "alta"),    # peso 0: solo se muestra, para detectar laterales en la lista
        },
        "lateral": {                        # proyección ofensiva y recuperación
            "centros_90": (2.5, "alta"),
            "entradas_ganadas_90": (2.5, "alta"),
            "intercepciones_90": (2.0, "alta"),
            "asistencias_90": (0.5, "alta"),
            "faltas_recibidas_90": (1.0, "alta"),
            "faltas_cometidas_90": (0.5, "baja"),
            "amarillas_90": (0.5, "baja"),
            "on_off": (1.0, "alta"),
        },
    },
    "GK": {
        "general": {
            "pct_atajadas_aj": (5.0, "alta"),       # % de atajadas ajustado por tiros recibidos
            "goles_recibidos_90": (0.5, "baja"),
            "pct_penales_atajados_aj": (0.5, "alta"),   # % de penales atajados, ajustado por penales enfrentados
            "pct_vallas_invictas": (0.5, "alta"),       # % de partidos sin recibir gol (depende del equipo)
        },
    },
}

# Columnas informativas (no entran al puntaje) que se muestran para interpretar mejor el ranking.
# En arqueros, el volumen de tiros recibidos dice qué tan confiable es el porcentaje de atajadas.
INFO_EXTRA = {"GK": ["partidos", "tiros_al_arco_recibidos", "goles_recibidos", "pct_atajadas", "margen_atajadas",
                     "penales_enfrentados", "penales_atajados"]}

# Métricas cuyo valor depende mucho de qué tan bueno es el equipo (no solo del jugador)
EQUIPO_DEPENDIENTES = {"on_off", "goles_recibidos_90", "pct_vallas_invictas",
                       "goles_contra_en_cancha_90", "diferencia_en_cancha_90"}

# Columnas que se pueden sumar al juntar varios equipos o varios años de un jugador
SUMABLES_CAMPO = [
    "minutos", "partidos", "titular", "goles", "goles_sin_penal", "asistencias",
    "tiros", "tiros_al_arco", "entradas_ganadas", "intercepciones", "faltas_cometidas",
    "faltas_recibidas", "centros", "amarillas", "rojas", "goles_equipo_en_cancha",
    "goles_contra_en_cancha", "diferencia_en_cancha",
]
SUMABLES_ARQUERO = [
    "minutos", "partidos", "titular", "goles_recibidos", "tiros_al_arco_recibidos",
    "atajadas", "vallas_invictas", "victorias", "empates", "derrotas",
    "penales_enfrentados", "penales_atajados",
]
# Tasas que no se suman: se promedian ponderando por minutos
TASAS_PONDERADAS = ["on_off"]
# Totales que se convierten a "por 90 minutos"
A_POR_90 = [
    "goles", "goles_sin_penal", "asistencias", "tiros", "tiros_al_arco", "entradas_ganadas",
    "intercepciones", "faltas_cometidas", "faltas_recibidas", "centros", "amarillas", "rojas",
    "goles_equipo_en_cancha", "goles_contra_en_cancha", "diferencia_en_cancha", "goles_recibidos",
]
K_TIROS = 30.0                # tiros "de nivel promedio" que se suman para ajustar goles_por_tiro y pct_tiros_al_arco
Z_MAX = 3.0                   # los puntajes z se recortan a ±3 para que un valor extremo no domine
K_PENALES = 8.0               # penales "de nivel promedio" que se suman a cada arquero (hay muy pocos casos)
K_MIN, K_MAX = 50.0, 1000.0   # límites de la fuerza del ajuste del % de atajadas (en tiros)


# ---------------------------------------------------------------------------
# Lectura y agregación
# ---------------------------------------------------------------------------
def leer_vista(conn, vista: str, anios: list[int]) -> pd.DataFrame:
    sql = text(f"SELECT * FROM {vista} WHERE anio IN :anios").bindparams(
        bindparam("anios", expanding=True))
    return pd.read_sql(sql, conn, params={"anios": anios})


def agregar_por_jugador(df: pd.DataFrame, sumables: list[str]) -> pd.DataFrame:
    """Una fila por jugador: suma los totales de todos sus equipos y años elegidos."""
    sumables = [c for c in sumables if c in df.columns]
    df = df.sort_values("minutos", ascending=False)       # el equipo con más minutos primero
    agg = {c: "sum" for c in sumables}
    agg.update(nombre="first", posicion="first", edad="max", anio_nacimiento="first",
               equipo=lambda s: " / ".join(dict.fromkeys(s.dropna())))
    out = df.groupby("jugador_id", as_index=False).agg(agg).rename(columns={"equipo": "equipos"})
    for c in TASAS_PONDERADAS:
        if c in df.columns:
            valores = pd.to_numeric(df[c], errors="coerce")
            peso = df["minutos"].where(valores.notna(), 0)
            num = (valores.fillna(0) * peso).groupby(df["jugador_id"]).sum()
            den = peso.groupby(df["jugador_id"]).sum()
            out[c] = out["jugador_id"].map(num / den.where(den > 0))
    return out


def agregar_metricas(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    p90 = df["minutos"] / 90
    for c in A_POR_90:
        if c in df.columns:
            df[f"{c}_90"] = df[c] / p90.where(p90 > 0)
    if "tiros" in df.columns:                           # eficiencia de definición
        # Con pocos tiros estas tasas son puro azar: se acercan al promedio de la posición (corrección bayesiana)
        grupo = df["posicion"].astype(str).str.split(",").str[0] if "posicion" in df.columns \
            else pd.Series("all", index=df.index)
        tiros = df["tiros"].fillna(0)
        for nuevo, num in (("pct_tiros_al_arco", "tiros_al_arco"), ("goles_por_tiro", "goles_sin_penal")):
            x = df[num].fillna(0)
            p0 = (x.groupby(grupo).transform("sum") / tiros.groupby(grupo).transform("sum")).fillna(0)
            df[nuevo] = (x + K_TIROS * p0) / (tiros + K_TIROS) * (100 if nuevo == "pct_tiros_al_arco" else 1)
    if "tiros_al_arco_recibidos" in df.columns:         # porcentaje de atajadas, definición de FBref
        t = df["tiros_al_arco_recibidos"].where(df["tiros_al_arco_recibidos"] > 0)
        df["pct_atajadas"] = (t - df["goles_recibidos"]) / t * 100
        df["pct_vallas_invictas"] = df["vallas_invictas"] / df["partidos"].where(df["partidos"] > 0) * 100
    return df


# ---------------------------------------------------------------------------
# Puntaje
# ---------------------------------------------------------------------------
def peso_equipo(pesos: dict) -> float:
    """Porcentaje del puntaje que viene de métricas que dependen del equipo."""
    total = sum(p for p, _ in pesos.values())
    equipo = sum(p for m, (p, _) in pesos.items() if m in EQUIPO_DEPENDIENTES)
    return equipo / total * 100


def puntuar(pool: pd.DataFrame, pesos: dict) -> pd.DataFrame:
    """Añade columnas z_<métrica> y 'puntaje' comparando a todos los del pool.

    Cada métrica se estandariza (z = (valor - promedio) / desviación estándar del grupo), se invierte
    si es de tipo "baja", se recorta a ±Z_MAX y se combina con los pesos. El resultado se lleva a una
    escala donde 50 = promedio del grupo y +10 = una desviación estándar mejor (rango 0-100).
    """
    pool = pool.copy()
    usados = {m: v for m, v in pesos.items() if m in pool.columns}
    faltan = [m for m in pesos if m not in usados]
    if faltan:
        print(f"  aviso: métricas sin datos que se ignoran: {faltan}")
    total = sum(p for p, _ in usados.values())
    compuesto = pd.Series(0.0, index=pool.index)
    for metrica, (peso, sentido) in usados.items():
        x = pd.to_numeric(pool[metrica], errors="coerce")
        sd = x.std(ddof=0)
        z = (x - x.mean()) / sd if sd and sd > 0 else pd.Series(0.0, index=x.index)
        if sentido == "baja":
            z = -z
        z = z.clip(-Z_MAX, Z_MAX)
        z = z.fillna(z.min() if z.notna().any() else 0.0)     # sin dato = el peor valor del grupo
        pool[f"z_{metrica}"] = z.round(2)
        compuesto += peso * z
    compuesto = compuesto / total
    sd = compuesto.std(ddof=0)
    if sd and sd > 0:
        pool["puntaje"] = (50 + 10 * (compuesto - compuesto.mean()) / sd).clip(0, 100).round(1)
    else:
        pool["puntaje"] = 50.0
    return pool


def ajustar_atajadas(a: pd.DataFrame, k_fijo: float | None = None) -> pd.DataFrame:
    """Ajusta el % de atajadas según los tiros recibidos (corrección bayesiana empírica).

    Con pocos tiros, el porcentaje observado es muy ruidoso. Se calcula el promedio de la liga (p0) y
    cuánta de la variación entre arqueros es real y cuánta es azar; de ahí sale k, la cantidad de tiros
    "de nivel promedio" que se suman a cada arquero. Quien tiene muchos tiros casi no cambia; quien
    tiene pocos se acerca al promedio. También calcula el margen de error (+/-, 95%) en puntos.
    """
    a = a.copy()
    n = a["tiros_al_arco_recibidos"].fillna(0)
    ataj = (n - a["goles_recibidos"]).fillna(0)
    con_tiros = n > 0
    k = np.nan
    if con_tiros.sum() >= 5:
        p0 = ataj[con_tiros].sum() / n[con_tiros].sum()
        tasa = ataj[con_tiros] / n[con_tiros]
        var_obs = (n[con_tiros] * (tasa - p0) ** 2).sum() / n[con_tiros].sum()
        var_azar = p0 * (1 - p0) * con_tiros.sum() / n[con_tiros].sum()
        if k_fijo is not None:
            k = float(k_fijo)                    # fuerza del ajuste elegida por el usuario
        else:
            tau2 = var_obs - var_azar
            k = p0 * (1 - p0) / tau2 - 1 if tau2 > 0 else K_MAX
            k = float(np.clip(k, K_MIN, K_MAX))
        aj = (ataj + k * p0) / (n + k)
        a["pct_atajadas_aj"] = aj * 100
        a["margen_atajadas"] = 1.96 * np.sqrt(aj * (1 - aj) / (n + k + 1)) * 100
    else:
        a["pct_atajadas_aj"] = a["pct_atajadas"]
        a["margen_atajadas"] = np.nan
    # Penales: con 0 a 6 penales por arquero el porcentaje es puro azar, así que se acerca al promedio de la liga
    if "penales_enfrentados" in a.columns and "penales_atajados" in a.columns:
        pe = a["penales_enfrentados"].fillna(0)
        pa = a["penales_atajados"].fillna(0)
        p0 = pa.sum() / pe.sum() if pe.sum() > 0 else 0.0
        a["pct_penales_atajados_aj"] = (pa + K_PENALES * p0) / (pe + K_PENALES) * 100
    a.attrs["k_atajadas"] = k
    return a


def ranking(df: pd.DataFrame, posicion: str, perfil: str, min_minutos: int, edad_min, edad_max,
            top: int, incluir_sin_edad: bool = False):
    """Devuelve (ranking, excluidos_sin_edad).

    La edad solo filtra si se pide con edad_min / edad_max. En ese caso, quien no tenga edad
    conocida queda fuera, pero se devuelve aparte para poder avisar; con incluir_sin_edad=True
    se mantiene en el ranking (con la edad vacía).
    """
    pesos = PERFILES[posicion][perfil]
    pool = df[(df["pos_principal"] == posicion) & (df["minutos"] >= min_minutos)]
    if pool.empty:
        return pool, pool
    pool = puntuar(pool, pesos)
    sin_edad = pool["edad"].isna()
    ok = pd.Series(True, index=pool.index)
    if edad_max is not None:
        ok &= pool["edad"] <= edad_max
    if edad_min is not None:
        ok &= pool["edad"] >= edad_min
    filtra_edad = edad_max is not None or edad_min is not None
    if incluir_sin_edad:
        ok |= sin_edad
    excluidos = pool[sin_edad & ~ok] if filtra_edad else pool.iloc[0:0]
    pool = pool[ok]
    extra = [c for c in INFO_EXTRA.get(posicion, []) if c in pool.columns and c not in pesos]
    cols = (["nombre", "equipos", "edad", "minutos"] + extra + ["puntaje"]
            + [m for m in pesos if m in pool.columns])
    res = pool.sort_values("puntaje", ascending=False)[cols].head(top).reset_index(drop=True)
    return res, excluidos.sort_values("puntaje", ascending=False)


def construir(campo: pd.DataFrame, arqueros: pd.DataFrame, k_atajadas: float | None = None) -> dict[str, pd.DataFrame]:
    """DataFrames agregados y con métricas, listos para rankear, por posición."""
    c = agregar_metricas(agregar_por_jugador(campo, SUMABLES_CAMPO))
    c["pos_principal"] = c["posicion"].astype(str).str.split(",").str[0].str.strip()
    a = ajustar_atajadas(agregar_metricas(agregar_por_jugador(arqueros, SUMABLES_ARQUERO)), k_atajadas)
    a["pos_principal"] = "GK"
    return {"FW": c, "MF": c, "DF": c, "GK": a}


# ---------------------------------------------------------------------------
def main():
    todos_los_perfiles = sorted({p for perfiles in PERFILES.values() for p in perfiles})
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anios", nargs="+", type=int, default=[2024, 2025, 2026],
                    help="temporadas a considerar; siempre se suman en un solo cálculo (por defecto las tres)")
    ap.add_argument("--posicion", nargs="+", choices=list(PERFILES), default=list(PERFILES))
    ap.add_argument("--perfil", nargs="+", choices=todos_los_perfiles + ["todos"], default=["general"],
                    help="perfil(es) a usar; 'todos' = todos los perfiles de cada posición")
    ap.add_argument("--min-minutos", type=int, default=2700,
                    help="mínimo de minutos sumando todas las temporadas elegidas (por defecto 2700, unos 30 partidos)")
    ap.add_argument("--edad-max", type=int, default=None, help="filtro opcional (por defecto no se filtra por edad)")
    ap.add_argument("--edad-min", type=int, default=None, help="filtro opcional (por defecto no se filtra por edad)")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--k-atajadas", type=float, default=None,
                    help="fuerza del ajuste del %% de atajadas, en tiros (por defecto se estima con los datos; "
                         "más alto = más ajuste hacia el promedio; 0 = sin ajuste)")
    ap.add_argument("--incluir-sin-edad", action="store_true",
                    help="con un filtro de edad, mantiene a los jugadores sin edad conocida")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--puerto", type=int, default=3306)
    ap.add_argument("--usuario", default="root")
    ap.add_argument("--base", default="liga_colombiana")
    args = ap.parse_args()

    clave = os.environ.get("MYSQL_PWD") or getpass(f"Contraseña de MySQL para {args.usuario}: ")
    url = URL.create("mysql+pymysql", username=args.usuario, password=clave, host=args.host,
                     port=args.puerto, database=args.base, query={"charset": "utf8mb4"})
    with create_engine(url).connect() as conn:
        campo = leer_vista(conn, "v_jugadores", args.anios)
        arqueros = leer_vista(conn, "v_arqueros", args.anios)
    if campo.empty:
        raise SystemExit(f"No hay datos para las temporadas {args.anios}.")

    datos = construir(campo, arqueros, args.k_atajadas)
    SALIDA.mkdir(parents=True, exist_ok=True)
    etiqueta = "-".join(map(str, args.anios))
    pd.set_option("display.width", 220, "display.max_columns", 30)

    for pos in args.posicion:
        disponibles = list(PERFILES[pos])
        pedidos = disponibles if "todos" in args.perfil else [p for p in args.perfil if p in PERFILES[pos]]
        if not pedidos:
            print(f"\n{pos}: no existe el perfil {args.perfil}. Perfiles de {pos}: {disponibles}")
            continue
        for perfil in pedidos:
            res, excluidos = ranking(datos[pos], pos, perfil, args.min_minutos, args.edad_min,
                                     args.edad_max, args.top, args.incluir_sin_edad)
            filtro_edad = ""
            if args.edad_min is not None or args.edad_max is not None:
                filtro_edad = f" | edad {args.edad_min or ''}-{args.edad_max or ''}"
            print(f"\n=== {pos} · {perfil} | temporadas {args.anios} | mín. {args.min_minutos} min{filtro_edad} ===")
            print(f"  Peso de métricas que dependen del equipo: {peso_equipo(PERFILES[pos][perfil]):.0f}% del puntaje")
            print("  Puntaje: 50 = promedio del grupo; +10 = una desviación estándar mejor que el promedio")
            k = datos["GK"].attrs.get("k_atajadas") if pos == "GK" else None
            if k is not None and not np.isnan(k):
                print(f"  % de atajadas ajustado: equivale a sumar {k:.0f} tiros de nivel promedio a cada arquero; "
                      f"'margen_atajadas' es el margen de error (+/-, puntos)")
            if len(excluidos):
                nombres = ", ".join(f"{n} ({s})" for n, s in zip(excluidos["nombre"].head(6), excluidos["puntaje"].head(6)))
                print(f"  Nota: {len(excluidos)} jugador(es) sin edad conocida quedaron fuera por el filtro de edad "
                      f"(nombre y puntaje): {nombres}{' ...' if len(excluidos) > 6 else ''}. "
                      f"Usa --incluir-sin-edad para verlos.")
            if res.empty:
                print("  Sin candidatos con esos filtros.")
                continue
            print(res.round(2).to_string())
            ruta = SALIDA / f"ranking_{pos}_{perfil}_{etiqueta}.csv"
            res.to_csv(ruta, index=False, encoding="utf-8-sig")
            print(f"  -> guardado en {ruta}")


if __name__ == "__main__":
    main()
