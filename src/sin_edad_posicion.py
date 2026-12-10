#!/usr/bin/env python3
"""
Lista los jugadores de campo que no tienen edad / año de nacimiento o posición en los datos
de FBref, y dice cuántos de ellos importan (por minutos jugados) y cuántos se pueden
recuperar con datos del mismo jugador en otra temporada.

Uso (en la carpeta del proyecto):
    python src/sin_edad_posicion.py
    python src/sin_edad_posicion.py --min-relevante 450

No modifica ningún dato ni necesita MySQL. Solo requiere pandas.
Salida: pantalla y data/revision/sin_edad_o_posicion.csv
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

CSV = Path("data/processed/jugadores_todas_las_temporadas.csv")
OUT = Path("data/revision/sin_edad_o_posicion.csv")


def edad_entera(serie: pd.Series) -> pd.Series:
    """'28.0' o '48-349' (años-días) -> años como número."""
    return pd.to_numeric(serie.astype(str).str.split("-").str[0], errors="coerce")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, default=CSV)
    ap.add_argument("--min-relevante", type=int, default=450,
                    help="minutos a partir de los cuales un jugador se considera relevante (por defecto 450)")
    args = ap.parse_args()
    if not args.csv.exists():
        sys.exit(f"No encuentro {args.csv}. Ejecuta primero descargar_fbref_primera_a.py --offline.")

    df = pd.read_csv(args.csv, dtype={"fbref_id": str})
    df["edad"] = edad_entera(df["Age"])
    df["nacimiento"] = pd.to_numeric(df["Born"], errors="coerce")
    df["minutos"] = pd.to_numeric(df["Playing Time_Min"], errors="coerce").fillna(0)
    df["goles"] = pd.to_numeric(df.get("Performance_Gls"), errors="coerce")
    df["asist"] = pd.to_numeric(df.get("Performance_Ast"), errors="coerce")

    sin_edad = df["edad"].isna() & df["nacimiento"].isna()
    sin_pos = df["Pos"].isna()
    prob = df[sin_edad | sin_pos].copy()
    prob["falta"] = [", ".join(x for x, c in (("edad/nacimiento", e), ("posición", p)) if c)
                     for e, p in zip(sin_edad[prob.index], sin_pos[prob.index])]

    print(f"Filas de jugadores de campo: {len(df)}")
    print(f"  sin edad ni año de nacimiento: {int(sin_edad.sum())}")
    print(f"  sin posición:                  {int(sin_pos.sum())}")
    print(f"  con alguno de los dos:         {len(prob)} ({len(prob) / len(df):.1%})")
    print(f"  con los dos a la vez:          {int((sin_edad & sin_pos).sum())}")

    print("\nPor temporada:")
    print(prob.groupby("temporada").size().to_string())

    print("\nPor minutos jugados:")
    rangos = pd.cut(prob["minutos"], [-1, 0, 89, 449, 899, 1799, 10000],
                    labels=["0", "1-89", "90-449", "450-899", "900-1799", "1800+"])
    print(rangos.value_counts().sort_index().to_string())

    # ¿Se puede completar con otra fila del mismo jugador? (otra temporada u otro equipo)
    nac_conocido = df.dropna(subset=["fbref_id", "nacimiento"]).drop_duplicates("fbref_id") \
                     .set_index("fbref_id")["nacimiento"]
    pos_conocida = df.dropna(subset=["fbref_id", "Pos"]).sort_values("minutos", ascending=False) \
                     .drop_duplicates("fbref_id").set_index("fbref_id")["Pos"]
    prob["nacimiento_recuperado"] = prob["fbref_id"].map(nac_conocido).where(sin_edad[prob.index])
    prob["pos_recuperada"] = prob["fbref_id"].map(pos_conocida).where(sin_pos[prob.index])
    rec_edad = prob["nacimiento_recuperado"].notna()
    rec_pos = prob["pos_recuperada"].notna()
    prob["recuperable"] = ((~sin_edad[prob.index] | rec_edad) & (~sin_pos[prob.index] | rec_pos))
    print(f"\nSe pueden completar con otra fila del mismo jugador: {int(prob['recuperable'].sum())} "
          f"de {len(prob)} (el resto no tiene ese dato en ninguna temporada)")

    rel = prob[(prob["minutos"] >= args.min_relevante) & (~prob["recuperable"])] \
        .sort_values("minutos", ascending=False)
    print(f"\nRelevantes ({args.min_relevante}+ minutos) y sin forma de recuperar el dato: {len(rel)}")
    if len(rel):
        cols = ["temporada", "Player", "Squad", "Pos", "Age", "Born", "minutos", "goles", "asist", "falta"]
        print(rel[cols].head(30).to_string(index=False))
        if len(rel) > 30:
            print(f"  ... y {len(rel) - 30} más (están en el CSV)")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    cols = ["temporada", "fbref_id", "Player", "Squad", "Pos", "Age", "Born", "minutos", "goles", "asist",
            "falta", "recuperable", "nacimiento_recuperado", "pos_recuperada"]
    prob.sort_values("minutos", ascending=False)[cols].to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"\nGuardado en {OUT}")


if __name__ == "__main__":
    main()
