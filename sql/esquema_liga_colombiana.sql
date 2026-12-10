-- =====================================================================
-- Base de datos: jugadores de la Liga BetPlay (Primera A, Colombia)
-- Fuente principal: FBref (tablas por año completo: Apertura + Finalización)
-- Alcance: temporadas 2024, 2025 y 2026
-- Motor: MySQL 8+ / MariaDB. Ejecutar en DBeaver como script (Alt+X).
--
-- Si ya ejecutaste la versión anterior de este esquema (la que tenía la
-- tabla `torneos`), bórrala primero:   DROP DATABASE liga_colombiana;
-- =====================================================================

CREATE DATABASE IF NOT EXISTS liga_colombiana
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE liga_colombiana;

-- ---------------------------------------------------------------------
-- 1. CATÁLOGOS
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS temporadas (
  anio      SMALLINT UNSIGNED PRIMARY KEY,
  en_curso  TINYINT(1) NOT NULL DEFAULT 0
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS equipos (
  equipo_id  SMALLINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  nombre     VARCHAR(80) NOT NULL,
  UNIQUE KEY uq_equipo_nombre (nombre)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 2. JUGADORES (datos que no cambian de una temporada a otra)
--    Las columnas de Transfermarkt quedan vacías hasta que se carguen.
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS jugadores (
  jugador_id          INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  fbref_id            VARCHAR(20) NOT NULL,
  nombre              VARCHAR(120) NOT NULL,
  nombre_normalizado  VARCHAR(120) NOT NULL,   -- minúsculas y sin tildes, para cruzar fuentes
  nacionalidad        VARCHAR(10),             -- código FBref, ej. COL
  anio_nacimiento     SMALLINT UNSIGNED,
  transfermarkt_id    VARCHAR(20),
  fecha_nacimiento    DATE,
  altura_cm           SMALLINT UNSIGNED,
  pie_habil           ENUM('Derecho','Izquierdo','Ambidiestro'),
  UNIQUE KEY uq_fbref (fbref_id),
  UNIQUE KEY uq_transfermarkt (transfermarkt_id),
  KEY idx_nombre_norm (nombre_normalizado)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 3. PARTICIPACIONES: un jugador en un equipo durante una temporada.
--    Si cambió de equipo en el mismo año, tiene una fila por equipo.
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS participaciones (
  participacion_id  INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  jugador_id        INT UNSIGNED NOT NULL,
  equipo_id         SMALLINT UNSIGNED NOT NULL,
  anio              SMALLINT UNSIGNED NOT NULL,
  posicion          VARCHAR(10),               -- como la reporta FBref: DF, MF, FW, GK, FW,MF...
  edad              TINYINT UNSIGNED,
  UNIQUE KEY uq_participacion (jugador_id, equipo_id, anio),
  KEY idx_anio (anio),
  CONSTRAINT fk_part_jugador   FOREIGN KEY (jugador_id) REFERENCES jugadores(jugador_id),
  CONSTRAINT fk_part_equipo    FOREIGN KEY (equipo_id)  REFERENCES equipos(equipo_id),
  CONSTRAINT fk_part_temporada FOREIGN KEY (anio)       REFERENCES temporadas(anio)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 4. ESTADÍSTICAS DE JUGADORES DE CAMPO (FBref: stats, shooting, defense,
--    misc y playingtime). Para la liga colombiana FBref no ofrece xG,
--    pases, posesión ni creación de gol.
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS est_jugador (
  participacion_id          INT UNSIGNED PRIMARY KEY,

  -- Tiempo de juego
  partidos                  SMALLINT UNSIGNED,
  titular                   SMALLINT UNSIGNED,
  minutos                   INT UNSIGNED,
  partidos_90               DECIMAL(8,2),
  min_por_partido           SMALLINT UNSIGNED,
  pct_minutos               DECIMAL(6,1),       -- % de los minutos del equipo
  min_por_titularidad       SMALLINT UNSIGNED,
  partidos_completos        SMALLINT UNSIGNED,
  suplencias                SMALLINT UNSIGNED,  -- veces que entró como suplente
  min_por_suplencia         SMALLINT UNSIGNED,
  suplente_no_usado         SMALLINT UNSIGNED,

  -- Producción ofensiva
  goles                     SMALLINT UNSIGNED,
  asistencias               SMALLINT UNSIGNED,
  goles_mas_asistencias     SMALLINT UNSIGNED,
  goles_sin_penal           SMALLINT UNSIGNED,
  penales_marcados          SMALLINT UNSIGNED,
  penales_intentados        SMALLINT UNSIGNED,
  goles_90                  DECIMAL(8,2),
  asistencias_90            DECIMAL(8,2),
  goles_mas_asistencias_90  DECIMAL(8,2),
  goles_sin_penal_90        DECIMAL(8,2),
  ga_sin_penal_90           DECIMAL(8,2),

  -- Disciplina
  amarillas                 SMALLINT UNSIGNED,
  doble_amarilla            SMALLINT UNSIGNED,
  rojas                     SMALLINT UNSIGNED,

  -- Tiros
  tiros                     SMALLINT UNSIGNED,
  tiros_al_arco             SMALLINT UNSIGNED,
  pct_tiros_al_arco         DECIMAL(6,1),
  tiros_90                  DECIMAL(8,2),
  tiros_al_arco_90          DECIMAL(8,2),
  goles_por_tiro            DECIMAL(8,2),
  goles_por_tiro_al_arco    DECIMAL(8,2),

  -- Defensa
  entradas_ganadas          SMALLINT UNSIGNED,
  intercepciones            SMALLINT UNSIGNED,

  -- Otros
  faltas_cometidas          SMALLINT UNSIGNED,
  faltas_recibidas          SMALLINT UNSIGNED,
  fueras_de_juego           SMALLINT UNSIGNED,
  centros                   SMALLINT UNSIGNED,
  autogoles                 SMALLINT UNSIGNED,

  -- Rendimiento del equipo con el jugador en cancha
  ppm_equipo                DECIMAL(6,2),       -- puntos por partido del equipo
  goles_equipo_en_cancha    SMALLINT,
  goles_contra_en_cancha    SMALLINT,
  diferencia_en_cancha      SMALLINT,
  diferencia_en_cancha_90   DECIMAL(8,2),
  on_off                    DECIMAL(8,2),       -- diferencia con él en cancha vs. en el banco

  CONSTRAINT fk_estj_part FOREIGN KEY (participacion_id) REFERENCES participaciones(participacion_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 5. ESTADÍSTICAS DE ARQUEROS (FBref: keepers)
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS est_arquero (
  participacion_id                  INT UNSIGNED PRIMARY KEY,
  partidos                          SMALLINT UNSIGNED,
  titular                           SMALLINT UNSIGNED,
  minutos                           INT UNSIGNED,
  partidos_90                       DECIMAL(8,2),
  goles_recibidos                   SMALLINT UNSIGNED,
  goles_recibidos_90                DECIMAL(8,2),
  tiros_al_arco_recibidos           SMALLINT UNSIGNED,
  atajadas                          SMALLINT UNSIGNED,
  pct_atajadas                      DECIMAL(6,1),
  victorias                         SMALLINT UNSIGNED,
  empates                           SMALLINT UNSIGNED,
  derrotas                          SMALLINT UNSIGNED,
  vallas_invictas                   SMALLINT UNSIGNED,
  pct_vallas_invictas               DECIMAL(6,1),
  penales_enfrentados               SMALLINT UNSIGNED,
  penales_convertidos_en_contra     SMALLINT UNSIGNED,
  penales_atajados                  SMALLINT UNSIGNED,
  penales_fallados_por_rival        SMALLINT UNSIGNED,
  pct_penales_atajados              DECIMAL(6,1),
  CONSTRAINT fk_esta_part FOREIGN KEY (participacion_id) REFERENCES participaciones(participacion_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 6. VISTAS LISTAS PARA ANÁLISIS
-- ---------------------------------------------------------------------

CREATE OR REPLACE VIEW v_jugadores AS
SELECT
  j.jugador_id, j.fbref_id, j.nombre, j.nacionalidad, j.anio_nacimiento,
  e.nombre AS equipo, p.anio, p.posicion, p.edad,
  s.*
FROM participaciones p
JOIN jugadores j  ON j.jugador_id = p.jugador_id
JOIN equipos e    ON e.equipo_id  = p.equipo_id
JOIN est_jugador s ON s.participacion_id = p.participacion_id;

CREATE OR REPLACE VIEW v_arqueros AS
SELECT
  j.jugador_id, j.fbref_id, j.nombre, j.nacionalidad, j.anio_nacimiento,
  e.nombre AS equipo, p.anio, p.posicion, p.edad,
  a.*
FROM participaciones p
JOIN jugadores j   ON j.jugador_id = p.jugador_id
JOIN equipos e     ON e.equipo_id  = p.equipo_id
JOIN est_arquero a ON a.participacion_id = p.participacion_id;
