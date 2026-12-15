"""Builds a self-contained HTML training/health report from the local garmin.db.

Usage:
    python -m garmin_analysis.report                 # writes report.html next to garmin.db
    python -m garmin_analysis.report --out out.html
    python -m garmin_analysis.report --weak-feel-threshold 50
"""

from __future__ import annotations

import argparse
import html
from datetime import datetime, timezone
from pathlib import Path

from garmin_analysis import data
from garmin_analysis.charts import line_chart
from garmin_mcp.db import DB_PATH

CAUSE_LABELS = {
    "sono": ("Sono", "violet"),
    "estresse_carga": ("Estresse / carga acumulada", "orange"),
    "indeterminado": ("Indeterminado", "gray"),
}

FEEL_LABELS = {0: "Muito fraca", 25: "Fraca", 50: "Normal", 75: "Forte", 100: "Muito forte"}

CHIP_COLORS = {
    "violet": "#6a4ce2",
    "orange": "#f47230",
    "gray": "#666666",
}

CSS = """
body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #191919;
       background: #f9f9f9; margin: 0; padding: 0 0 64px; }
.wrap { max-width: 880px; margin: 0 auto; padding: 32px 24px; }
h1 { font-size: 26px; margin-bottom: 4px; }
h2 { font-size: 19px; margin-top: 48px; border-bottom: 1px solid #e7e7e7; padding-bottom: 8px; }
h3 { font-size: 15px; margin-top: 28px; color: #333; }
p.subtitle { color: #666666; margin-top: 0; }
.card { background: #ffffff; border: 1px solid #e7e7e7; border-radius: 8px; padding: 16px 20px; margin: 16px 0; }
.stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.stat { background: #ffffff; border: 1px solid #e7e7e7; border-radius: 8px; padding: 12px 16px; }
.stat .label { font-size: 12px; color: #666666; }
.stat .value { font-size: 22px; font-weight: 600; margin-top: 2px; }
.stat .delta { font-size: 12px; color: #666666; margin-top: 2px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; margin-top: 8px; }
th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid #e7e7e7; }
th { color: #666666; font-weight: 600; font-size: 12px; }
.chart { margin: 20px 0; }
.chart-table summary { cursor: pointer; color: #666666; font-size: 12px; margin-top: 6px; }
.chart-table table { font-size: 12px; }
.chip { display: inline-block; padding: 2px 8px; border-radius: 999px; color: #ffffff;
        font-size: 12px; font-weight: 600; }
.note { color: #666666; font-size: 13px; }
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
@media (max-width: 720px) { .grid-2 { grid-template-columns: 1fr; } }
footer { color: #666666; font-size: 12px; margin-top: 48px; border-top: 1px solid #e7e7e7; padding-top: 16px; }
"""


def _esc(value) -> str:
    return html.escape(str(value)) if value is not None else ""


def _stat(label: str, value: str, delta: str | None = None) -> str:
    delta_html = f'<div class="delta">{_esc(delta)}</div>' if delta else ""
    return f'<div class="stat"><div class="label">{_esc(label)}</div><div class="value">{_esc(value)}</div>{delta_html}</div>'


def _cause_chip(cause: str) -> str:
    label, slot = CAUSE_LABELS.get(cause, (cause, "gray"))
    color = CHIP_COLORS.get(slot, "#666666")
    return f'<span class="chip" style="background:{color}">{_esc(label)}</span>'


def _trend_note(first: float | None, second: float | None, unit: str = "") -> str | None:
    if first is None or second is None:
        return None
    delta = round(second - first, 1)
    direction = "subiu" if delta > 0 else "caiu" if delta < 0 else "ficou estável"
    return f"{first}{unit} → {second}{unit} ({direction} {abs(delta)}{unit}, 1ª vs 2ª metade do período)"


def _build_overview(summary: dict) -> str:
    activity_rows = "".join(
        f"<tr><td>{_esc(a['activity_type'])}</td><td>{a['n']}</td></tr>" for a in summary["activity_counts"]
    )
    hrv_rows = "".join(f"<tr><td>{_esc(s['status'])}</td><td>{s['n']}</td></tr>" for s in summary["hrv_status_counts"])
    availability_rows = "".join(
        f"<tr><td>{_esc(label)}</td><td>{summary['table_counts'].get(table, 0)}</td>"
        f"<td>{'Disponível' if summary['table_counts'].get(table, 0) else 'Sem dados neste período'}</td></tr>"
        for table, label in data.DATA_AVAILABILITY_TABLES.items()
    )

    stats = "".join(
        [
            _stat("Período coberto", f"{summary['first_date']} a {summary['last_date']}"),
            _stat(
                "Sono — score médio",
                summary["sleep_score_mean"] or "—",
                _trend_note(summary["sleep_score_first_half"], summary["sleep_score_second_half"]),
            ),
            _stat(
                "FC repouso média",
                f"{summary['resting_hr_mean']} bpm" if summary["resting_hr_mean"] else "—",
                _trend_note(summary["resting_hr_first_half"], summary["resting_hr_second_half"], " bpm"),
            ),
            _stat("Training Readiness médio", summary["readiness_mean"] or "—"),
        ]
    )

    return f"""
    <h2>Resumo geral</h2>
    <div class="stat-grid">{stats}</div>

    <h3>Treinos por tipo</h3>
    <table><thead><tr><th>Tipo</th><th>Sessões</th></tr></thead><tbody>{activity_rows}</tbody></table>

    <h3>Distribuição de status de VFC (HRV)</h3>
    <table><thead><tr><th>Status</th><th>Dias</th></tr></thead><tbody>{hrv_rows}</tbody></table>

    <h3>Dados disponíveis no banco local</h3>
    <table><thead><tr><th>Categoria</th><th>Registros</th><th>Status</th></tr></thead><tbody>{availability_rows}</tbody></table>
    """


def _build_training_section(conn) -> str:
    weekly = data.weekly_summary(conn)
    pace = data.weekly_running_pace(conn)

    weeks = [w["week"] for w in weekly]
    distance_chart = line_chart(
        weeks, [w["distance_km"] for w in weekly], title="Volume semanal (km, todos os treinos)", unit=" km"
    )
    load_chart = line_chart(weeks, [w["load"] for w in weekly], title="Carga de treino semanal (training load)")
    hr_chart = line_chart(
        weeks, [w["avg_hr"] for w in weekly], title="FC média semanal (todos os treinos)", unit=" bpm"
    )

    pace_weeks = [w["week"] for w in pace]
    pace_chart = line_chart(
        pace_weeks,
        [w["pace_sec_per_km"] for w in pace],
        title="Ritmo médio semanal de corrida",
        value_fmt="{:.0f}",
        unit=" s/km",
        lower_is_better=True,
    )
    running_hr_chart = line_chart(
        pace_weeks, [w["avg_hr"] for w in pace], title="FC média semanal nas corridas", unit=" bpm"
    )

    return f"""
    <h2>Evolução dos treinos (semana a semana)</h2>
    <p class="note">Ritmo em segundos por km — para converter, 360 s/km = 6:00/km. Valores agregados por semana (todas as modalidades, salvo indicado).</p>
    <div class="grid-2">{distance_chart}{load_chart}</div>
    <div class="grid-2">{pace_chart}{running_hr_chart}</div>
    {hr_chart}
    """


def _build_recovery_section(conn) -> str:
    weekly = data.weekly_health_metrics(conn)
    weeks = [w["week"] for w in weekly]

    sleep_chart = line_chart(
        weeks, [w["sleep_score"] for w in weekly], title="Score de sono — média semanal", color="violet"
    )
    sleep_hours_chart = line_chart(
        weeks,
        [w["sleep_hours"] for w in weekly],
        title="Horas de sono — média semanal",
        unit="h",
        value_fmt="{:.1f}",
        color="violet",
    )
    hr_chart = line_chart(weeks, [w["resting_hr"] for w in weekly], title="FC de repouso — média semanal", unit=" bpm")
    hrv_chart = line_chart(
        weeks, [w["hrv"] for w in weekly], title="VFC (HRV) noturna — média semanal", unit=" ms", color="aqua"
    )
    stress_chart = line_chart(weeks, [w["stress"] for w in weekly], title="Estresse médio — média semanal", color="red")
    bb_chart = line_chart(
        weeks, [w["body_battery_wake"] for w in weekly], title="Body Battery ao acordar — média semanal", color="green"
    )

    return f"""
    <h2>Sono, recuperação e estresse</h2>
    <div class="grid-2">{sleep_chart}{sleep_hours_chart}</div>
    <div class="grid-2">{hrv_chart}{bb_chart}</div>
    <div class="grid-2">{hr_chart}{stress_chart}</div>
    """


def _build_weight_section(conn) -> str:
    rows = data.weight_history(conn)
    if not rows:
        return '<h2>Peso</h2><p class="note">Sem registros de peso neste período.</p>'
    table_rows = "".join(
        f"<tr><td>{_esc(r['calendar_date'])}</td><td>{r['weight_kg']} kg</td><td>{r['bmi'] or '—'}</td></tr>"
        for r in rows
    )
    note = ""
    if len(rows) < 10:
        note = '<p class="note">Poucos registros — não é suficiente para uma tendência confiável.</p>'
    return f"""
    <h2>Peso</h2>
    {note}
    <table><thead><tr><th>Data</th><th>Peso</th><th>IMC</th></tr></thead><tbody>{table_rows}</tbody></table>
    """


def _build_weak_workouts_section(conn, feel_threshold: int) -> str:
    weak = data.identify_weak_workouts(conn, feel_threshold)
    if not weak:
        return (
            "<h2>Treinos fracos: sono ou estresse/carga?</h2>"
            '<p class="note">Nenhum treino de corrida foi autoavaliado como fraco/muito fraco neste período.</p>'
        )

    rows = []
    for w in weak:
        feel_label = FEEL_LABELS.get(w["feel"], w["feel"])
        rows.append(
            "<tr>"
            f"<td>{_esc(w['date'])}</td>"
            f"<td>{_esc(w['activity_name'])}</td>"
            f"<td>{_esc(feel_label)}</td>"
            f"<td>{w['distance_km']} km @ {_esc(w['pace'])}</td>"
            f"<td>{w['avg_hr'] or '—'} bpm</td>"
            f"<td>{w['sleep_hours'] if w['sleep_hours'] is not None else '—'} h "
            f"(score {w['sleep_score'] if w['sleep_score'] is not None else '—'})</td>"
            f"<td>{w['readiness_score'] if w['readiness_score'] is not None else '—'} "
            f"({_esc(w['readiness_level'] or '—')})</td>"
            f"<td>{_cause_chip(w['cause'])}</td>"
            "</tr>"
        )

    cause_counts = {}
    for w in weak:
        cause_counts[w["cause"]] = cause_counts.get(w["cause"], 0) + 1
    summary_bits = ", ".join(
        f"{CAUSE_LABELS[c][0]}: {n}" for c, n in sorted(cause_counts.items(), key=lambda kv: -kv[1])
    )

    return f"""
    <h2>Treinos fracos: sono ou estresse/carga?</h2>
    <p class="note">Treinos de corrida autoavaliados como "fraco" ou "muito fraco" (feel ≤ {feel_threshold}), com a
    causa mais provável segundo a decomposição do Training Readiness daquele dia
    (fator de sono vs. o pior entre estresse / carga de treino (ACWR) / VFC).
    Quando nenhum fator está claramente degradado, a causa é marcada como indeterminada —
    pode ser calor, percurso, doença ou outro fator não capturado nestes dados.</p>
    <p><strong>{len(weak)} treino(s) fraco(s) encontrados.</strong> Distribuição de causa: {summary_bits}.</p>
    <table>
      <thead><tr><th>Data</th><th>Treino</th><th>Feel</th><th>Distância/ritmo</th><th>FC média</th>
      <th>Sono (noite anterior)</th><th>Training Readiness</th><th>Causa provável</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table>
    """


def build_html(conn, feel_threshold: int = data.WEAK_FEEL_THRESHOLD) -> str:
    summary = data.overall_summary(conn)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    body = "".join(
        [
            _build_overview(summary),
            _build_training_section(conn),
            _build_recovery_section(conn),
            _build_weak_workouts_section(conn, feel_threshold),
            _build_weight_section(conn),
        ]
    )

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Relatório de treino e saúde — garmin-givemydata</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <h1>Relatório de treino e saúde</h1>
  <p class="subtitle">Gerado em {generated_at} a partir dos dados locais em garmin.db — nada sai desta máquina.</p>
  {body}
  <footer>
    Gerado por <code>python -m garmin_analysis.report</code>. Reexecute a qualquer momento para atualizar
    com os dados mais recentes sincronizados pelo garmin-givemydata.
  </footer>
</div>
</body>
</html>"""


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Gera um relatório HTML de treino/saúde a partir do garmin.db local.")
    parser.add_argument(
        "--db", type=str, default=None, help="Caminho para garmin.db (padrão: resolução normal do projeto)"
    )
    parser.add_argument(
        "--out", type=str, default=None, help="Caminho do HTML de saída (padrão: report.html ao lado do garmin.db)"
    )
    parser.add_argument(
        "--weak-feel-threshold",
        type=int,
        default=data.WEAK_FEEL_THRESHOLD,
        help="Valor máximo de 'feel' (0-100) considerado treino fraco (padrão: 25)",
    )
    args = parser.parse_args(argv)

    if args.db:
        conn = data.get_connection(args.db)
        data.init_db(conn)
    else:
        conn = data.connect()

    try:
        html_out = build_html(conn, feel_threshold=args.weak_feel_threshold)
    finally:
        conn.close()

    default_db = Path(args.db) if args.db else Path(DB_PATH)
    out_path = Path(args.out) if args.out else default_db.parent / "report.html"
    out_path.write_text(html_out, encoding="utf-8")
    print(f"Relatório gerado: {out_path}")


if __name__ == "__main__":
    main()
