"""Professional timetable HTML, PDF, and Excel rendering."""

from __future__ import annotations

import html
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from timetable import PERIODS, WEEKDAYS, faculty_display_name


def subject_information(
    rows: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return subject details with the faculty actually assigned in the schedule."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    faculty_for_code: dict[str, set[str]] = {}
    for row in rows:
        faculty_for_code.setdefault(row["subject_code"], set()).add(row["faculty_id"])

    information: list[dict[str, Any]] = []
    for index, subject in enumerate(subjects, start=1):
        code = str(subject["subject_code"])
        faculty_labels = []
        for faculty_id in sorted(faculty_for_code.get(code, set())):
            faculty = faculty_by_id.get(faculty_id)
            if faculty:
                faculty_labels.append(
                    f"{faculty_id} - {faculty_display_name(faculty)}"
                )
        information.append(
            {
                "sl": index,
                "code": code,
                "name": str(subject["subject_name"]),
                "credits": int(subject.get("credits", 0)),
                "course_type": str(subject.get("course_type", "Theory")),
                "faculty": ", ".join(faculty_labels) or "Not assigned",
            }
        )
    return information


def _metadata(metadata: dict[str, Any], section: str) -> dict[str, str]:
    return {
        "college_name": str(metadata.get("college_name", "COLLEGE TIMETABLE")),
        "academic_year": str(metadata.get("academic_year", "")),
        "semester": str(metadata.get("semester", "")),
        "section": section,
        "classroom_number": str(metadata.get("classroom_number", "")),
        "version": str(metadata.get("version", "")),
        "effective_date": str(metadata.get("effective_date", "")),
        "saturday_rule": str(
            metadata.get("saturday_rule", "No classes on 1st and 3rd Saturdays")
        ),
    }


def _grid(rows: list[dict[str, Any]]) -> dict[tuple[str, int], dict[str, Any]]:
    grid: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        grid[(row["day"], int(row["period_number"]))] = row
    return grid


def _class_cell(row: dict[str, Any]) -> str:
    return (
        f"<strong>{html.escape(row['subject_code'])}</strong>"
        f"<br>{html.escape(row['subject_name'])}"
        f"<br><span>{html.escape(row['faculty_name'])}</span>"
        f"<br><small>{html.escape(row['room_number'])}</small>"
    )


def timetable_html(
    rows: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    metadata: dict[str, Any],
    section: str,
    label_name: str = "Section",
) -> str:
    """Build a responsive traditional timetable with merged duration cells."""
    details = _metadata(metadata, section)
    grid = _grid(rows)
    info = subject_information(rows, subjects, faculties)
    table_rows = []
    for day in WEEKDAYS:
        cells = [f"<th>{day}</th>"]
        period = 1
        while period <= len(PERIODS):
            row = grid.get((day, period))
            if row:
                duration = int(row.get("duration", 1))
                colspan = 2 if duration == 2 else 1
                cells.append(
                    f'<td class="class-cell" colspan="{colspan}">{_class_cell(row)}</td>'
                )
                period += duration
            else:
                cells.append('<td class="empty-cell"></td>')
                period += 1
            if period == 3:
                cells.append(
                    '<td class="break-cell">Tea Break<br><small>10:20-10:40</small></td>'
                )
            if period == 5:
                cells.append(
                    '<td class="break-cell">Lunch Break<br><small>12:30-13:25</small></td>'
                )
        table_rows.append("<tr>" + "".join(cells) + "</tr>")

    subject_rows = "".join(
        "<tr>"
        f"<td>{item['sl']}</td>"
        f"<td>{html.escape(item['code'])}</td>"
        f"<td>{html.escape(item['name'])}</td>"
        f"<td>{item['credits']}</td>"
        f"<td>{html.escape(item['course_type'])}</td>"
        f"<td>{html.escape(item['faculty'])}</td>"
        "</tr>"
        for item in info
    )
    return f"""
    <style>
      .college-timetable {{ color:#111; font-family:Arial,sans-serif; overflow-x:auto; }}
      .college-timetable table {{ border-collapse:collapse; width:100%; min-width:980px; }}
      .college-timetable th,.college-timetable td {{ border:1px solid #222; padding:7px; text-align:center; }}
      .college-timetable .heading {{ background:#eef2f6; font-size:20px; font-weight:bold; letter-spacing:.04em; }}
      .college-timetable .meta {{ background:#f8fafc; text-align:left; font-size:12px; }}
      .college-timetable .period-head {{ background:#dce5ee; font-weight:bold; }}
      .college-timetable .timings {{ background:#f3f6f9; font-size:11px; }}
      .college-timetable .class-cell {{ background:#fff; min-width:90px; height:74px; }}
      .college-timetable .class-cell span {{ color:#324d67; font-size:11px; }}
      .college-timetable .empty-cell {{ background:#fff; }}
      .college-timetable .break-cell {{ background:#e6eef5; font-weight:bold; width:76px; }}
      .college-timetable .subject-heading {{ background:#dce5ee; font-weight:bold; }}
      @media print {{
        .college-timetable {{ overflow:visible; }}
        .college-timetable table {{ min-width:0; font-size:9px; }}
        .college-timetable .class-cell {{ height:58px; }}
      }}
    </style>
    <div class="college-timetable">
      <table>
        <tr><th class="heading" colspan="10">{html.escape(details['college_name'])}</th></tr>
        <tr>
          <td class="meta" colspan="10">
            Academic Year: <strong>{html.escape(details['academic_year'])}</strong>
            &nbsp;&nbsp; Semester: <strong>{html.escape(details['semester'])}</strong>
            &nbsp;&nbsp; {html.escape(label_name)}:
            <strong>{html.escape(details['section'])}</strong>
            &nbsp;&nbsp; Classroom: <strong>{html.escape(details['classroom_number'])}</strong>
            &nbsp;&nbsp; Version: <strong>{html.escape(details['version'])}</strong>
            &nbsp;&nbsp; Effective Date: <strong>{html.escape(details['effective_date'])}</strong>
          </td>
        </tr>
        <tr><td class="meta" colspan="10">{html.escape(details['saturday_rule'])}</td></tr>
        <tr class="period-head">
          <th>Day</th><th>P1</th><th>P2</th><th>Tea Break</th><th>P3</th><th>P4</th>
          <th>Lunch Break</th><th>P5</th><th>P6</th><th>P7</th>
        </tr>
        <tr class="timings">
          <th>Time</th><th>{PERIODS[0]}</th><th>{PERIODS[1]}</th><th>10:20-10:40</th>
          <th>{PERIODS[2]}</th><th>{PERIODS[3]}</th><th>12:30-13:25</th>
          <th>{PERIODS[4]}</th><th>{PERIODS[5]}</th><th>{PERIODS[6]}</th>
        </tr>
        {"".join(table_rows)}
      </table>
      <br>
      <table>
        <tr><th class="subject-heading" colspan="6">SUBJECT INFORMATION</th></tr>
        <tr class="period-head">
          <th>Sl.</th><th>Course Code</th><th>Course Name</th><th>Credits</th>
          <th>Type</th><th>Faculty</th>
        </tr>
        {subject_rows}
      </table>
    </div>
    """


def timetable_pdf_bytes(
    rows: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    metadata: dict[str, Any],
    section: str,
) -> bytes:
    """Render the timetable and subject table to a printable PDF."""
    details = _metadata(metadata, section)
    grid = _grid(rows)
    info = subject_information(rows, subjects, faculties)
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "Title",
        parent=styles["Title"],
        alignment=TA_CENTER,
        fontSize=14,
        leading=17,
    )
    meta_style = ParagraphStyle(
        "Meta",
        parent=styles["Normal"],
        alignment=TA_LEFT,
        fontSize=8,
        leading=10,
    )
    cell_style = ParagraphStyle(
        "Cell",
        parent=styles["Normal"],
        alignment=TA_CENTER,
        fontSize=7,
        leading=8,
    )
    story = [
        Paragraph(details["college_name"], title_style),
        Paragraph(
            f"Academic Year: {details['academic_year']} &nbsp;&nbsp; "
            f"Semester: {details['semester']} &nbsp;&nbsp; "
            f"Section: {details['section']} &nbsp;&nbsp; "
            f"Classroom: {details['classroom_number']} &nbsp;&nbsp; "
            f"Version: {details['version']} &nbsp;&nbsp; "
            f"Effective Date: {details['effective_date']}",
            meta_style,
        ),
        Paragraph(details["saturday_rule"], meta_style),
        Spacer(1, 4 * mm),
    ]
    table_data = [
        ["Day", "P1", "P2", "Tea Break", "P3", "P4", "Lunch Break", "P5", "P6", "P7"],
        [
            "Time",
            PERIODS[0],
            PERIODS[1],
            "10:20-10:40",
            PERIODS[2],
            PERIODS[3],
            "12:30-13:25",
            PERIODS[4],
            PERIODS[5],
            PERIODS[6],
        ],
    ]
    spans = []
    for day_index, day in enumerate(WEEKDAYS, start=2):
        row_data = [day]
        period = 1
        while period <= len(PERIODS):
            row = grid.get((day, period))
            if row:
                duration = int(row.get("duration", 1))
                content = (
                    f"<b>{row['subject_code']}</b><br/>"
                    f"{row['subject_name']}<br/>"
                    f"{row['faculty_name']}<br/>"
                    f"{row['room_number']}"
                )
                row_data.append(Paragraph(content, cell_style))
                if duration == 2:
                    row_data.append("")
                    spans.append(("SPAN", (len(row_data) - 2, day_index), (len(row_data) - 1, day_index)))
                period += duration
            else:
                row_data.append("")
                period += 1
            if period == 3:
                row_data.append("Tea Break")
            if period == 5:
                row_data.append("Lunch Break")
        table_data.append(row_data)

    timetable_table = Table(
        table_data,
        colWidths=[45, 65, 65, 62, 65, 65, 62, 65, 65, 65],
        repeatRows=2,
    )
    timetable_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#dce5ee")),
                ("BACKGROUND", (3, 2), (3, -1), colors.HexColor("#e6eef5")),
                ("BACKGROUND", (6, 2), (6, -1), colors.HexColor("#e6eef5")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("FONTNAME", (0, 0), (-1, 1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 1), 7),
                ("ROWBACKGROUNDS", (0, 2), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                *spans,
            ]
        )
    )
    story.extend([timetable_table, Spacer(1, 5 * mm), Paragraph("SUBJECT INFORMATION", title_style)])
    subject_data = [["Sl.", "Course Code", "Course Name", "Credits", "Type", "Faculty"]]
    subject_data.extend(
        [
            str(item["sl"]),
            item["code"],
            item["name"],
            str(item["credits"]),
            item["course_type"],
            item["faculty"],
        ]
        for item in info
    )
    subject_table = Table(
        subject_data,
        colWidths=[25, 75, 160, 45, 80, 280],
        repeatRows=1,
    )
    subject_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce5ee")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ]
        )
    )
    story.append(subject_table)
    document.build(story)
    return output.getvalue()


def timetable_excel_bytes(
    rows: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    metadata: dict[str, Any],
    section: str,
) -> bytes:
    """Render the timetable and subject table to a printable Excel workbook."""
    details = _metadata(metadata, section)
    grid = _grid(rows)
    info = subject_information(rows, subjects, faculties)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Timetable"
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells("A1:J1")
    sheet["A1"] = details["college_name"]
    sheet["A1"].font = Font(bold=True, size=16)
    sheet["A1"].alignment = Alignment(horizontal="center")

    metadata_labels = [
        ("A3", "Academic Year", "B3", details["academic_year"]),
        ("C3", "Semester", "D3", details["semester"]),
        ("E3", "Section", "F3", details["section"]),
        ("G3", "Classroom", "H3", details["classroom_number"]),
        ("I3", "Version", "J3", details["version"]),
    ]
    for label_cell, label, value_cell, value in metadata_labels:
        sheet[label_cell] = label
        sheet[value_cell] = value
        sheet[label_cell].font = Font(bold=True)
        sheet[label_cell].alignment = Alignment(horizontal="right")
        sheet[value_cell].alignment = Alignment(horizontal="left")
    sheet["A4"] = "Effective Date"
    sheet["B4"] = details["effective_date"]
    sheet["A4"].font = Font(bold=True)
    sheet["A5"] = details["saturday_rule"]
    sheet.merge_cells("A5:J5")
    sheet["A5"].alignment = Alignment(horizontal="center")
    sheet["A5"].font = Font(bold=True)

    headers = ["Day", "P1", "P2", "Tea Break", "P3", "P4", "Lunch Break", "P5", "P6", "P7"]
    timings = ["Time", *PERIODS[:2], "10:20-10:40", *PERIODS[2:4], "12:30-13:25", *PERIODS[4:]]
    for column, value in enumerate(headers, start=1):
        sheet.cell(6, column, value)
    for column, value in enumerate(timings, start=1):
        sheet.cell(7, column, value)

    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="DCE5EE")
    break_fill = PatternFill("solid", fgColor="E6EEF5")
    for row_number in (6, 7):
        for column in range(1, 11):
            cell = sheet.cell(row_number, column)
            cell.fill = header_fill
            cell.border = border
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for day_index, day in enumerate(WEEKDAYS, start=8):
        sheet.cell(day_index, 1, day)
        period = 1
        while period <= len(PERIODS):
            row = grid.get((day, period))
            column = 2 + period - 1
            if period >= 3:
                column += 1
            if period >= 5:
                column += 1
            if row:
                duration = int(row.get("duration", 1))
                sheet.cell(
                    day_index,
                    column,
                    f"{row['subject_code']}\n{row['subject_name']}\n"
                    f"{row['faculty_name']}\n{row['room_number']}",
                )
                if duration == 2:
                    sheet.merge_cells(
                        start_row=day_index,
                        start_column=column,
                        end_row=day_index,
                        end_column=column + 1,
                    )
                period += duration
            else:
                period += 1
            if period == 3:
                sheet.cell(day_index, 4, "Tea Break")
            if period == 5:
                sheet.cell(day_index, 7, "Lunch Break")

    for row_number in range(8, 14):
        for column in range(1, 11):
            cell = sheet.cell(row_number, column)
            cell.border = border
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.font = Font(size=9)
            if column in (4, 7):
                cell.fill = break_fill
                cell.font = Font(bold=True, size=9)
        sheet.row_dimensions[row_number].height = 62

    subject_start = 16
    sheet.merge_cells(start_row=subject_start, start_column=1, end_row=subject_start, end_column=6)
    sheet.cell(subject_start, 1, "SUBJECT INFORMATION")
    sheet.cell(subject_start, 1).font = Font(bold=True)
    sheet.cell(subject_start, 1).alignment = Alignment(horizontal="center")
    subject_headers = ["Sl.", "Course Code", "Course Name", "Credits", "Type", "Faculty"]
    for column, value in enumerate(subject_headers, start=1):
        sheet.cell(subject_start + 1, column, value)
    for row_number in range(subject_start + 1, subject_start + 2):
        for column in range(1, 7):
            sheet.cell(row_number, column).fill = header_fill
            sheet.cell(row_number, column).border = border
            sheet.cell(row_number, column).font = Font(bold=True)
            sheet.cell(row_number, column).alignment = Alignment(horizontal="center")
    for offset, item in enumerate(info, start=subject_start + 2):
        values = [
            item["sl"],
            item["code"],
            item["name"],
            item["credits"],
            item["course_type"],
            item["faculty"],
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(offset, column, value)
            cell.border = border
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for column in range(1, 11):
        sheet.column_dimensions[get_column_letter(column)].width = (
            12 if column in (1, 4, 7) else 15
        )
    sheet.column_dimensions["A"].width = 14
    sheet.column_dimensions["B"].width = 17
    sheet.column_dimensions["C"].width = 28
    sheet.column_dimensions["F"].width = 28
    sheet.freeze_panes = "A8"
    sheet.print_area = f"A1:J{subject_start + len(info) + 1}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_options.horizontalCentered = True

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
