"""Printable PDF attachment for emailed reports."""

from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _value(value, suffix=''):
    if value is None or value == '':
        return '-'
    if isinstance(value, float):
        value = round(value, 2)
    return f'{value}{suffix}'


def build_report_pdf(report, summary, insights, sensor_rows):
    """Return an A4 landscape report with a repeating header for dated records."""
    buffer = BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(
        buffer, pagesize=page_size, leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=16 * mm, bottomMargin=17 * mm,
        title=report.title, author='ShrimplySmart',
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('ReportTitle', parent=styles['Title'], fontSize=17,
                                 leading=21, textColor=colors.HexColor('#123454'))
    heading_style = ParagraphStyle('ReportHeading', parent=styles['Heading2'], fontSize=10,
                                   leading=13, spaceBefore=10, spaceAfter=5)
    body_style = ParagraphStyle('ReportBody', parent=styles['BodyText'], fontSize=8,
                                leading=11, spaceAfter=4)
    cell_style = ParagraphStyle('ReportCell', parent=body_style, fontSize=7,
                                leading=9, spaceAfter=0)
    header_style = ParagraphStyle('ReportHeaderCell', parent=cell_style,
                                  textColor=colors.white)
    story = [Paragraph(escape(report.title), title_style)]
    season = summary.get('season') or {}
    period = summary.get('period') or {}
    totals = summary.get('totals') or {}
    feeding = summary.get('feeding') or {}
    harvest = summary.get('harvest') or {}
    forecast = summary.get('growth_forecast') or {}
    daily = summary.get('daily_rows') or []
    start = season.get('start_date') or period.get('start') or report.start_date.date().isoformat()
    end = season.get('end_date') or period.get('end') or report.end_date.date().isoformat()
    if report.report_type == 'seasonal' and season.get('is_active'):
        end = 'Active'
    story.append(Paragraph(f'{escape(str(start))} to {escape(str(end))} | '
                           f'{escape(report.get_report_type_display())}', body_style))

    def section_table(title, rows, widths=None):
        story.append(Paragraph(title, heading_style))
        cells = [[Paragraph(escape(str(k)), cell_style),
                  Paragraph(escape(_value(v)), cell_style)] for k, v in rows]
        table = Table(cells, colWidths=widths or [52 * mm, 100 * mm], hAlign='LEFT')
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#eef6fb')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('LINEBELOW', (0, 0), (-1, -2), .3, colors.HexColor('#d6e4ec')),
        ]))
        story.append(table)

    if report.report_type == 'seasonal':
        section_table('Season overview', [
            ('Season', season.get('name') or report.title),
            ('Status', 'Active' if season.get('is_active') else 'Ended'),
            ('Days with data', totals.get('days_with_data') or len(daily)),
            ('Total feed', _value(totals.get('total_feed_kg') or feeding.get('total_kg'), ' kg')),
            ('Total harvest', _value(totals.get('total_harvest_kg') or harvest.get('total_kg'), ' kg')),
            ('Current shrimp quantity', season.get('current_shrimp_quantity')),
            ('Average shrimp weight', _value(season.get('average_shrimp_weight_grams'), ' g')),
        ])
        if forecast:
            section_table('Growth forecast', [
                ('Predicted harvest', _value(forecast.get('predicted_harvest_kg'), ' kg')),
                ('Actual harvest', _value(forecast.get('actual_harvest_kg'), ' kg')),
                ('Final average weight', _value(forecast.get('final_abw_g'), ' g')),
                ('Model', (forecast.get('meta') or {}).get('model_version')),
            ])

    story.append(Paragraph('Sensor summary', heading_style))
    sensor_data = [['Parameter', 'Average', 'Minimum', 'Maximum'], *sensor_rows]
    sensor_table = Table(sensor_data, colWidths=[42 * mm, 35 * mm, 35 * mm, 35 * mm],
                         repeatRows=1, hAlign='LEFT')
    sensor_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#123454')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f2f7fa')]),
        ('GRID', (0, 0), (-1, -1), .3, colors.HexColor('#d6e4ec')),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(sensor_table)

    story.append(Paragraph('Insights', heading_style))
    if insights:
        for item in insights:
            label = str(item.get('parameter') or '').replace('_', ' ').title()
            story.append(Paragraph(f'<b>{escape(label)}:</b> '
                                   f'{escape(str(item.get("message") or ""))}', body_style))
    else:
        story.append(Paragraph('No insights for this report.', body_style))

    if daily:
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph('Dated records', heading_style))
        columns = [
            ('date', 'Date', 26), ('shrimp_count', 'Shrimp qty', 23),
            ('avg_weight_grams', 'Avg wt g', 18), ('avg_daily_gain_g', 'ADG g/day', 19),
            ('avg_temperature', 'Temp C', 18), ('avg_ph', 'pH', 13),
            ('avg_turbidity', 'Turb NTU', 20), ('avg_tds', 'TDS ppm', 23),
            ('weather_temperature', 'Weather C', 22), ('feed_kg', 'Feed kg', 19),
            ('harvest_kg', 'Harvest kg', 22),
        ]
        rows = [[Paragraph(escape(label), header_style) for _, label, _ in columns]]
        for record in daily:
            rows.append([Paragraph(escape(_value(record.get(key))), cell_style)
                         for key, _, _ in columns])
        table = LongTable(rows, colWidths=[width * mm for _, _, width in columns],
                          repeatRows=1, hAlign='LEFT')
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#123454')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f2f7fa')]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LINEBELOW', (0, 0), (-1, 0), .6, colors.HexColor('#123454')),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
        ]))
        story.append(table)

    def footer(canvas, current_doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#64748b'))
        canvas.drawString(15 * mm, 9 * mm, 'ShrimplySmart report')
        canvas.drawRightString(page_size[0] - 15 * mm, 9 * mm,
                               f'Page {current_doc.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
