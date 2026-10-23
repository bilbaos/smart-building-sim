"""Geometria sloneczna i model promieniowania.

Pozycja Slonca liczona jest wg algorytmu NOAA (rownanie czasu i deklinacja jako
szeregi Fouriera), a rozklad promieniowania na plaszczyzne nachylona - wg
izotropowego modelu nieba. Taki poziom szczegolowosci jest wystarczajacy dla
symulacji zyskow slonecznych przez okna i produkcji PV, a jednoczesnie jest w
pelni deterministyczny i nie wymaga zadnych danych zewnetrznych.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import acos, atan2, cos, degrees, exp, pi, radians, sin, tan

SOLAR_CONSTANT_W_M2 = 1361.0
GROUND_ALBEDO = 0.20
# Wykladniki tlumienia promieniowania przez zachmurzenie (przyblizenie Kastena-Czeplaka).
CLOUD_GHI_EXPONENT = 3.4
CLOUD_GHI_FACTOR = 0.75
CLOUD_DNI_EXPONENT = 1.6
CLEAR_SKY_DIFFUSE_FRACTION = 0.10
HAURWITZ_COEFFICIENT_W_M2 = 1098.0
HAURWITZ_EXTINCTION = 0.057


@dataclass(frozen=True)
class SolarPosition:
    """Pozycja Slonca.

    Wysokosc nad horyzontem oraz azymut liczony od polnocy zgodnie z ruchem wskazowek zegara.
    """

    elevation_deg: float
    azimuth_deg: float

    @property
    def is_up(self) -> bool:
        return self.elevation_deg > 0.0


@dataclass(frozen=True)
class Irradiance:
    """Skladowe promieniowania slonecznego w W/m2."""

    ghi: float
    dni: float
    dhi: float

    @classmethod
    def zero(cls) -> Irradiance:
        return cls(ghi=0.0, dni=0.0, dhi=0.0)


def solar_position(
    moment: datetime,
    latitude_deg: float,
    longitude_deg: float,
    utc_offset_hours: float,
) -> SolarPosition:
    """Pozycja Slonca dla naiwnego znacznika czasu w strefie o podanym przesunieciu UTC."""
    day_of_year = moment.timetuple().tm_yday
    hour = moment.hour + moment.minute / 60.0 + moment.second / 3600.0

    gamma = 2.0 * pi / 365.0 * (day_of_year - 1 + (hour - 12.0) / 24.0)

    equation_of_time = 229.18 * (
        0.000075
        + 0.001868 * cos(gamma)
        - 0.032077 * sin(gamma)
        - 0.014615 * cos(2 * gamma)
        - 0.040849 * sin(2 * gamma)
    )
    declination = (
        0.006918
        - 0.399912 * cos(gamma)
        + 0.070257 * sin(gamma)
        - 0.006758 * cos(2 * gamma)
        + 0.000907 * sin(2 * gamma)
        - 0.002697 * cos(3 * gamma)
        + 0.001480 * sin(3 * gamma)
    )

    time_offset_minutes = equation_of_time + 4.0 * longitude_deg - 60.0 * utc_offset_hours
    true_solar_time = hour * 60.0 + time_offset_minutes
    hour_angle = radians(true_solar_time / 4.0 - 180.0)

    latitude = radians(latitude_deg)
    cos_zenith = sin(latitude) * sin(declination) + cos(latitude) * cos(declination) * cos(
        hour_angle
    )
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    elevation = 90.0 - degrees(acos(cos_zenith))

    azimuth_from_south = atan2(
        sin(hour_angle),
        cos(hour_angle) * sin(latitude) - tan(declination) * cos(latitude),
    )
    azimuth = (degrees(azimuth_from_south) + 180.0) % 360.0

    return SolarPosition(elevation_deg=elevation, azimuth_deg=azimuth)


def air_mass(elevation_deg: float) -> float:
    """Masa optyczna atmosfery; dla malych wysokosci ograniczona, by uniknac osobliwosci."""
    sin_elevation = sin(radians(max(elevation_deg, 1.0)))
    return 1.0 / max(sin_elevation, 0.02)


def clear_sky_dni(elevation_deg: float) -> float:
    """Promieniowanie bezposrednie przy bezchmurnym niebie (model Meinela)."""
    if elevation_deg <= 0.0:
        return 0.0
    return SOLAR_CONSTANT_W_M2 * 0.7 ** (air_mass(elevation_deg) ** 0.678)


def clear_sky_ghi(elevation_deg: float) -> float:
    """Promieniowanie calkowite na plaszczyzne pozioma przy bezchmurnym niebie (model Haurwitza).

    Model Meinela dla promieniowania bezposredniego przy nisko stojacym Sloncu zaniza
    GHI nawet kilkukrotnie (zima zmierzone GHI przekraczaloby wtedy wartosc
    "bezchmurna"), dlatego GHI liczone jest osobno, a roznica z DNI stanowi dyfuzje.
    """
    if elevation_deg <= 0.0:
        return 0.0
    sin_elevation = sin(radians(elevation_deg))
    return HAURWITZ_COEFFICIENT_W_M2 * sin_elevation * exp(-HAURWITZ_EXTINCTION / sin_elevation)


def irradiance(elevation_deg: float, cloud_cover: float) -> Irradiance:
    """Skladowe promieniowania dla zadanej wysokosci Slonca i stopnia zachmurzenia (0-1)."""
    if elevation_deg <= 0.0:
        return Irradiance.zero()

    cloud = max(0.0, min(1.0, cloud_cover))
    sin_elevation = sin(radians(elevation_deg))

    ghi = clear_sky_ghi(elevation_deg) * (1.0 - CLOUD_GHI_FACTOR * cloud**CLOUD_GHI_EXPONENT)
    dni = clear_sky_dni(elevation_deg) * max(0.0, 1.0 - cloud) ** CLOUD_DNI_EXPONENT
    dhi = max(ghi - dni * sin_elevation, CLEAR_SKY_DIFFUSE_FRACTION * ghi)
    return Irradiance(ghi=max(ghi, 0.0), dni=max(dni, 0.0), dhi=max(dhi, 0.0))


def cloud_cover_from_ghi(measured_ghi: float, elevation_deg: float) -> float | None:
    """Odwrotnosc modelu tlumienia - pozwala zamienic zmierzone GHI na efektywne zachmurzenie.

    Dzieki temu dane pomiarowe i model syntetyczny trafiaja do symulacji ta sama
    sciezka i zawsze sa ze soba spojne. Zwraca ``None``, gdy Slonce jest zbyt
    nisko, by odwrocenie bylo wiarygodne.
    """
    return cloud_cover_from_ratio(measured_ghi, clear_sky_ghi(elevation_deg))


def cloud_cover_from_ratio(measured_ghi: float, clear_sky_ghi_w_m2: float) -> float | None:
    """Efektywne zachmurzenie z ilorazu zmierzonego i bezchmurnego GHI.

    Wariant dla wartosci usrednionych: srednia godzinowa pomiaru musi byc porownana ze
    srednia bezchmurna z tej samej godziny, a nie z wartoscia w jednej chwili.
    """
    reference = clear_sky_ghi_w_m2
    if reference < 20.0:
        return None
    ratio = max(0.0, min(1.0, measured_ghi / reference))
    attenuation = (1.0 - ratio) / CLOUD_GHI_FACTOR
    attenuation = max(0.0, min(1.0, attenuation))
    return attenuation ** (1.0 / CLOUD_GHI_EXPONENT)


def surface_irradiance(
    components: Irradiance,
    position: SolarPosition,
    tilt_deg: float,
    surface_azimuth_deg: float,
) -> float:
    """Promieniowanie calkowite padajace na plaszczyzne o zadanym nachyleniu i azymucie (W/m2).

    ``tilt_deg`` = 0 oznacza plaszczyzne pozioma, 90 - pionowa (okno).
    """
    if not position.is_up:
        return 0.0

    tilt = radians(tilt_deg)
    elevation = radians(position.elevation_deg)
    azimuth_difference = radians(position.azimuth_deg - surface_azimuth_deg)

    cos_incidence = sin(elevation) * cos(tilt) + cos(elevation) * sin(tilt) * cos(
        azimuth_difference
    )
    direct = components.dni * max(0.0, cos_incidence)
    diffuse = components.dhi * (1.0 + cos(tilt)) / 2.0
    reflected = components.ghi * GROUND_ALBEDO * (1.0 - cos(tilt)) / 2.0
    return max(0.0, direct + diffuse + reflected)
