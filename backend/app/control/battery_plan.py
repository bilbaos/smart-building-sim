"""Plan pracy magazynu energii metoda programowania dynamicznego.

Magazyn decyduje o trzech rzeczach naraz: kiedy pokrywac zuzycie domu, kiedy
zachowac energie na drozsza godzine i czy oplaca sie ladowac go z sieci. Proste
progi cenowe nie widza, ze jutrzejsza nadwyzka PV i tak naladuje magazyn - wtedy
energia trzymana "na szczyt" albo dokupiona w nocy wypiera darmowa energie z PV,
ktora trafia do sieci po cenie oddania.

Plan minimalizuje koszt wymiany z siecia na calym horyzoncie prognozy:

    min  suma_t  c_t(g_t),   g_t = n_t + b_t
         c_t(g) = g * cena_zakupu_t   dla g >= 0
         c_t(g) = g * cena_oddania    dla g < 0

gdzie ``n_t`` to prognozowany bilans domu (odbiorniki minus PV), a ``b_t`` moc
magazynu po stronie instalacji (ladowanie dodatnie). Stan naladowania jest
dyskretyzowany, a funkcja wartosci liczona wstecz od konca horyzontu. Energia
pozostala na koniec horyzontu jest wyceniona zachowawczo, wiec plan nie dokupuje
energii na zapas poza horyzont prognozy.

Sposrod rozwiazan o tym samym koszcie wybierane jest to, ktore najmniej odbiega od
zwyklej autokonsumpcji - magazyn odchodzi od niej tylko wtedy, gdy przynosi to
zysk wynikajacy z prognozy.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Liczba przedzialow stanu naladowania w siatce programowania dynamicznego.
DEFAULT_SOC_LEVELS = 20
#: Kara za odejscie od autokonsumpcji (PLN/kWh) - rozstrzyga remisy na korzysc
#: zwyklej pracy magazynu, gdy inny plan nie przynosi wymiernego zysku.
DEVIATION_PENALTY_PLN_PER_KWH = 0.002
#: Tolerancja energii (kWh) przy klasyfikacji decyzji godzinowych.
ENERGY_TOLERANCE_KWH = 0.02


@dataclass(frozen=True)
class BatteryModel:
    """Parametry magazynu potrzebne planerowi."""

    capacity_kwh: float
    min_soc_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    efficiency_one_way: float


@dataclass(frozen=True)
class BatteryHour:
    """Decyzja planu dla jednej godziny horyzontu."""

    soc_end_kwh: float
    #: Ladowanie z sieci ponad nadwyzke z PV.
    grid_charge: bool
    #: Pokrywanie zuzycia domu z magazynu.
    discharge: bool
    #: Decyzja rowna zwyklej autokonsumpcji (magazyn reaguje tylko na bilans domu).
    natural: bool


@dataclass(frozen=True)
class BatteryPlan:
    hours: list[BatteryHour]
    #: Koszt wymiany z siecia wg prognozy, pomniejszony o wartosc energii
    #: pozostalej w magazynie na koniec horyzontu.
    expected_cost_pln: float
    #: Ten sam koszt dla zwyklej autokonsumpcji - punkt odniesienia planu.
    self_consumption_cost_pln: float

    @property
    def expected_gain_pln(self) -> float:
        return self.self_consumption_cost_pln - self.expected_cost_pln


def plan_battery(
    *,
    battery: BatteryModel,
    soc_kwh: float,
    net_load_kwh: list[float],
    import_prices: list[float],
    export_price: float,
    grid_limit_kw: float,
    first_hour_fraction: float = 1.0,
    levels: int = DEFAULT_SOC_LEVELS,
) -> BatteryPlan:
    """Wyznacza plan stanu naladowania na kolejne godziny horyzontu.

    ``net_load_kwh`` to prognozowany bilans domu w kolejnych godzinach (dodatni -
    pobor, ujemny - nadwyzka PV); ``first_hour_fraction`` uwzglednia, ze plan moze
    byc liczony w trakcie biezacej godziny.
    """
    hours = min(len(net_load_kwh), len(import_prices))
    if hours == 0:
        return BatteryPlan(hours=[], expected_cost_pln=0.0, self_consumption_cost_pln=0.0)

    usable_kwh = max(0.0, battery.capacity_kwh - battery.min_soc_kwh)
    levels = max(1, levels)
    step_kwh = usable_kwh / levels if usable_kwh > 0.0 else 0.0
    grid = [battery.min_soc_kwh + index * step_kwh for index in range(levels + 1)]
    fractions = [max(0.0, min(1.0, first_hour_fraction))] + [1.0] * (hours - 1)

    # Energia na koniec horyzontu jest warta tyle, ile pozwoli zaoszczedzic w
    # najtanszej godzinie horyzontu - wycena zachowawcza, ktora nie zacheca do
    # kupowania energii "na zapas".
    terminal_price = min(import_prices[:hours]) * battery.efficiency_one_way
    value_next = [-(soc - battery.min_soc_kwh) * terminal_price for soc in grid]
    values: list[list[float]] = [value_next]

    for hour in range(hours - 1, -1, -1):
        current = [
            _best_transition(
                battery=battery,
                soc=soc,
                net_kwh=net_load_kwh[hour] * fractions[hour],
                price=import_prices[hour],
                export_price=export_price,
                grid_limit_kwh=grid_limit_kw * fractions[hour],
                fraction=fractions[hour],
                grid=grid,
                step_kwh=step_kwh,
                value_next=value_next,
            )[0]
            for soc in grid
        ]
        values.append(current)
        value_next = current
    values.reverse()

    plan_hours: list[BatteryHour] = []
    expected_cost = 0.0
    soc = max(battery.min_soc_kwh, min(battery.capacity_kwh, soc_kwh))
    for hour in range(hours):
        fraction = fractions[hour]
        net_kwh = net_load_kwh[hour] * fraction
        _, target = _best_transition(
            battery=battery,
            soc=soc,
            net_kwh=net_kwh,
            price=import_prices[hour],
            export_price=export_price,
            grid_limit_kwh=grid_limit_kw * fraction,
            fraction=fraction,
            grid=grid,
            step_kwh=step_kwh,
            value_next=values[hour + 1],
        )
        battery_kwh = _ac_energy(battery, soc, target)
        expected_cost += _grid_cost(net_kwh + battery_kwh, import_prices[hour], export_price)
        natural = abs(target - _natural_soc(battery, soc, net_kwh, fraction)) <= (
            ENERGY_TOLERANCE_KWH
        )
        plan_hours.append(
            BatteryHour(
                soc_end_kwh=target,
                grid_charge=battery_kwh > max(0.0, -net_kwh) + ENERGY_TOLERANCE_KWH,
                discharge=battery_kwh < -ENERGY_TOLERANCE_KWH,
                natural=natural,
            )
        )
        soc = target
    expected_cost -= (soc - battery.min_soc_kwh) * terminal_price

    return BatteryPlan(
        hours=plan_hours,
        expected_cost_pln=round(expected_cost, 6),
        self_consumption_cost_pln=round(
            _self_consumption_cost(
                battery,
                soc_kwh,
                net_load_kwh[:hours],
                import_prices,
                export_price,
                fractions,
                terminal_price,
            ),
            6,
        ),
    )


def _best_transition(
    *,
    battery: BatteryModel,
    soc: float,
    net_kwh: float,
    price: float,
    export_price: float,
    grid_limit_kwh: float,
    fraction: float,
    grid: list[float],
    step_kwh: float,
    value_next: list[float],
) -> tuple[float, float]:
    """Najlepszy stan na koniec godziny i laczny koszt (godzina + reszta horyzontu)."""
    natural = _natural_soc(battery, soc, net_kwh, fraction)
    candidates = [*grid, natural, soc]

    best_cost = float("inf")
    best_target = natural
    for target in candidates:
        battery_kwh = _feasible_ac_energy(battery, soc, target, net_kwh, fraction, grid_limit_kwh)
        if battery_kwh is None:
            continue
        cost = _grid_cost(net_kwh + battery_kwh, price, export_price)
        cost += DEVIATION_PENALTY_PLN_PER_KWH * abs(target - natural)
        cost += _interpolate(value_next, grid, step_kwh, target)
        if cost < best_cost - 1e-12:
            best_cost = cost
            best_target = target
    return best_cost, best_target


def _feasible_ac_energy(
    battery: BatteryModel,
    soc: float,
    target: float,
    net_kwh: float,
    fraction: float,
    grid_limit_kwh: float,
) -> float | None:
    """Energia po stronie instalacji potrzebna do przejscia ``soc -> target``.

    Zwraca ``None``, gdy przejscie jest niewykonalne: przekracza moc magazynu,
    wymagaloby oddawania energii z magazynu do sieci (falownik pokrywa tylko
    zuzycie domu) albo ladowania z sieci ponad moc przylacza.
    """
    if target < battery.min_soc_kwh - 1e-9 or target > battery.capacity_kwh + 1e-9:
        return None
    battery_kwh = _ac_energy(battery, soc, target)
    if battery_kwh > 0.0:
        if battery_kwh > battery.max_charge_kw * fraction + 1e-9:
            return None
        if net_kwh + battery_kwh > max(grid_limit_kwh, net_kwh) + 1e-9:
            return None
    elif battery_kwh < 0.0:
        if -battery_kwh > battery.max_discharge_kw * fraction + 1e-9:
            return None
        if -battery_kwh > max(0.0, net_kwh) + 1e-9:
            return None
    return battery_kwh


def _ac_energy(battery: BatteryModel, soc: float, target: float) -> float:
    delta = target - soc
    if delta >= 0.0:
        return delta / max(battery.efficiency_one_way, 1e-9)
    return delta * battery.efficiency_one_way


def _natural_soc(battery: BatteryModel, soc: float, net_kwh: float, fraction: float) -> float:
    """Stan naladowania po godzinie zwyklej autokonsumpcji."""
    if net_kwh < 0.0:
        charge_kwh = min(-net_kwh, battery.max_charge_kw * fraction)
        return min(battery.capacity_kwh, soc + charge_kwh * battery.efficiency_one_way)
    discharge_kwh = min(net_kwh, battery.max_discharge_kw * fraction)
    return max(battery.min_soc_kwh, soc - discharge_kwh / max(battery.efficiency_one_way, 1e-9))


def _grid_cost(grid_kwh: float, price: float, export_price: float) -> float:
    if grid_kwh >= 0.0:
        return grid_kwh * price
    return grid_kwh * export_price


def _interpolate(values: list[float], grid: list[float], step_kwh: float, soc: float) -> float:
    if step_kwh <= 0.0 or len(values) == 1:
        return values[0]
    position = (soc - grid[0]) / step_kwh
    lower = max(0, min(len(values) - 2, int(position)))
    weight = max(0.0, min(1.0, position - lower))
    return values[lower] * (1.0 - weight) + values[lower + 1] * weight


def _self_consumption_cost(
    battery: BatteryModel,
    soc_kwh: float,
    net_load_kwh: list[float],
    import_prices: list[float],
    export_price: float,
    fractions: list[float],
    terminal_price: float,
) -> float:
    soc = max(battery.min_soc_kwh, min(battery.capacity_kwh, soc_kwh))
    total = 0.0
    for hour, net in enumerate(net_load_kwh):
        net_kwh = net * fractions[hour]
        target = _natural_soc(battery, soc, net_kwh, fractions[hour])
        battery_kwh = _ac_energy(battery, soc, target)
        total += _grid_cost(net_kwh + battery_kwh, import_prices[hour], export_price)
        soc = target
    return total - (soc - battery.min_soc_kwh) * terminal_price
