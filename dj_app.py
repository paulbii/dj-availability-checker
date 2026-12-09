"""
DJ Availability Checker - Streamlit Web Interface
Full-featured version with all query types, gig database, venue inquiries,
and nearby bookings. Matches the terminal and GUI versions.
"""

import streamlit as st
from datetime import date, datetime
import calendar
from dj_core import (
    init_google_sheets_from_dict,
    get_date_availability_data,
    get_columns_for_year,
    get_venue_inquiries_for_date,
    get_full_inquiries_for_date,
    get_nearby_bookings_for_dj,
    get_cache_info,
    clear_gig_cache,
    get_fully_booked_dates,
    get_bulk_availability_data,
    auto_clear_stale_cache,
    get_gig_database_bookings,
    html_color,
    dj_status,
    aag_column_text,
    dj_range_bucket,
)

# Page config
st.set_page_config(
    page_title="DJ Availability Checker",
    page_icon="🎵",
    layout="wide"
)


# Initialize Google Sheets
@st.cache_resource
def get_sheets_connection():
    """Initialize Google Sheets connection using Streamlit secrets"""
    credentials_dict = dict(st.secrets["gcp_service_account"])
    return init_google_sheets_from_dict(credentials_dict)


def render_dj_status(status):
    """Paint a dj_core.DJStatus as HTML. No rules here."""
    kind = "yellow" if status.kind == "warn" else status.kind
    out = html_color(kind, status.text)
    if status.warning:
        out += "  " + html_color("yellow", f"⚠️ {status.warning}")
    return out


# ── Dates ─────────────────────────────────────────────────────────────────────
# The year comes from the date typed, never from a dropdown. A year dropdown in
# the sidebar (default 2026) sent Henry the 2026 row for 2027/07/11 on
# 2026-12-08: his window had the sidebar collapsed. Each year is its own
# Matrix sheet, so a range stays inside one year.
#
# Dates are typed as MM-DD-YY in a plain text box, the way the terminal and GUI
# versions take them (Paul, 2026-12-08: the calendar widget was slower than
# typing). Each tab's inputs sit in a form, so Enter runs the check.

FIRST_DATE = date(2026, 1, 1)      # first year with a Matrix sheet the app knows
LAST_DATE = date(2027, 12, 31)     # dj_core.get_columns_for_year knows 2026 and 2027
DATE_HINT = "MM-DD-YY, e.g. 07-11-27"
_TYPED_FORMATS = ("%m-%d-%y", "%m-%d-%Y", "%m/%d/%y", "%m/%d/%Y")


def parse_typed_date(text):
    """'07-11-27' -> date(2027, 7, 11). Also takes 7-11-27, 07/11/27, 07/11/2027
    and 07-11-2027. ValueError with a one-line message when blank, unreadable,
    or outside the years that have a Matrix sheet."""
    text = (text or "").strip()
    if not text:
        raise ValueError(f"Enter a date as {DATE_HINT}.")
    for fmt in _TYPED_FORMATS:
        try:
            picked = datetime.strptime(text, fmt).date()
            break
        except ValueError:
            continue
    else:
        raise ValueError(f"Could not read '{text}'. Use {DATE_HINT}.")
    if not FIRST_DATE <= picked <= LAST_DATE:
        raise ValueError(f"{picked:%m-%d-%y} is outside {FIRST_DATE.year}-{LAST_DATE.year}, "
                         f"the years with a Matrix sheet.")
    return picked


def typed_range(start_text, end_text, blank_start=None):
    """Typed Start and End -> (date, date). A blank End means Dec 31 of the
    Start year. A blank Start is an error unless blank_start says what it means."""
    if blank_start is not None and not (start_text or "").strip():
        start = blank_start
    else:
        start = parse_typed_date(start_text)
    if not (end_text or "").strip():
        return start, date(start.year, 12, 31)
    return start, parse_typed_date(end_text)


def sheet_and_month_day(d):
    """A picked date -> (Matrix sheet name, 'MM-DD'), the pair dj_core takes."""
    return str(d.year), d.strftime("%m-%d")


def date_heading(d):
    """'Sun 07-11-27': the day and the MM-DD-YY the other tools use."""
    return d.strftime("%a %m-%d-%y")


def same_year_range(start, end):
    """(sheet name, start datetime, end datetime); ValueError when the range is
    backwards or crosses a year."""
    if start > end:
        raise ValueError("Start date must be before end date.")
    if start.year != end.year:
        raise ValueError("Start and end must be in the same year (each year is its own sheet).")
    return (str(start.year),
            datetime(start.year, start.month, start.day),
            datetime(end.year, end.month, end.day))


def default_date(today=None):
    today = today or date.today()
    return today if FIRST_DATE <= today <= LAST_DATE else FIRST_DATE


def date_box(label, key, placeholder="07-11-27"):
    """A plain text box for one date. Returns the text typed; parse_typed_date reads it."""
    return st.text_input(label, key=key, placeholder=placeholder,
                         help=f"Type {DATE_HINT}. The year comes from what you type. Enter runs it.")


def range_boxes(prefix, start_placeholder="07-11-27"):
    """Start and End text boxes side by side. Returns the two strings typed."""
    col_a, col_b = st.columns(2)
    with col_a:
        start = date_box("Start", f"{prefix}_start", start_placeholder)
    with col_b:
        end = date_box("End", f"{prefix}_end", "blank = Dec 31")
    return start, end


def range_label(start, end):
    return f"{start:%m-%d-%y} to {end:%m-%d-%y}"


# ── Tab: Check Specific Date ──────────────────────────────────────────────────

def tab_check_date(service, spreadsheet, spreadsheet_id, client):
    """Check availability for a specific date."""

    col1, col2 = st.columns([2, 3])

    with col1:
        with st.form("single_form", border=False):
            typed = date_box("Date", "single_date")
            check_button = st.form_submit_button("Check Availability", type="primary",
                                                 use_container_width=True)
        refresh_button = st.button("🔄 Refresh", help="Clear cache & fetch fresh data")

        if refresh_button:
            clear_gig_cache()
            st.success("Cache cleared! Click 'Check Availability' for fresh data.")
            st.rerun()

        if check_button:
            try:
                picked = parse_typed_date(typed)
            except ValueError as e:
                st.error(str(e))
                return
            year, month_day = sheet_and_month_day(picked)

            with st.spinner('Checking availability...'):
                result = get_date_availability_data(year, month_day, service, spreadsheet, spreadsheet_id)

            if result is None or (isinstance(result, dict) and 'error' in result):
                if result is None:
                    st.error("An unexpected error occurred.")
                elif result['error'] == 'invalid_format':
                    st.error("Invalid date format.")
                elif result['error'] == 'not_found':
                    st.error(f"No data found for {result['formatted_date']}")
                elif result['error'] == 'worksheet_not_found':
                    st.error(f"Worksheet '{year}' not found")
            else:
                st.session_state['single_result'] = result
                venue_info = get_venue_inquiries_for_date(result['formatted_date'], client, year=int(year))
                st.session_state['single_venue_info'] = venue_info

    # Display results
    if 'single_result' in st.session_state:
        result = st.session_state['single_result']
        year = str(result['date_obj'].year)
        venue_info = st.session_state.get('single_venue_info', {'booked': [], 'not_booked': []})

        st.markdown("---")
        st.subheader(f"📅 {date_heading(result['date_obj'])}")

        columns = get_columns_for_year(year)
        gig_bookings = result.get('gig_bookings', {'assigned': {}, 'unassigned': []})
        assigned_bookings = gig_bookings.get('assigned', {})
        unassigned_bookings = gig_bookings.get('unassigned', [])

        st.markdown("#### DJ Status")
        status_col1, status_col2 = st.columns(2)

        selected_data = result['selected_data']
        date_obj = result['date_obj']
        dj_items = []

        for col_letter in sorted(columns.keys()):
            label = columns[col_letter]
            if label in selected_data and label != "Date":
                value = selected_data[label]

                if label == "TBA":
                    if unassigned_bookings:
                        venues = [b.get('venue', 'Unknown') for b in unassigned_bookings]
                        formatted_value = html_color("red", f"BOOKED ({', '.join(venues)})")
                    elif value and ("booked" in str(value).lower() or "aag" in str(value).lower()):
                        formatted_value = html_color("red", value)
                    else:
                        formatted_value = html_color("dim", value) if value else ""
                    dj_items.append((label, formatted_value))

                elif label == "AAG":
                    vl = str(value).lower()
                    if "reserved" in vl:
                        formatted_value = html_color("red", aag_column_text(value, selected_data, result.get('aag_couple', '')))
                    else:
                        formatted_value = html_color("dim", value) if value else ""
                    dj_items.append((label, formatted_value))

                else:
                    gig = assigned_bookings.get(label)
                    status = dj_status(label, value, date_obj, year, gig, aag_couple=result.get('aag_couple', ''))
                    if status.can_book and not gig:
                        nearby = get_nearby_bookings_for_dj(label, date_obj, year, service, spreadsheet, spreadsheet_id)
                        status = dj_status(label, value, date_obj, year, gig, nearby, aag_couple=result.get('aag_couple', ''))
                    dj_items.append((label, render_dj_status(status)))

        mid_point = len(dj_items) // 2 + len(dj_items) % 2

        with status_col1:
            for label, formatted_value in dj_items[:mid_point]:
                st.markdown(f"**{label}:** {formatted_value}", unsafe_allow_html=True)

        with status_col2:
            for label, formatted_value in dj_items[mid_point:]:
                st.markdown(f"**{label}:** {formatted_value}", unsafe_allow_html=True)

        # Availability summary
        st.markdown("---")
        st.markdown("#### 📊 Availability Summary")

        avail = result['availability']

        summary_col1, summary_col2, summary_col3 = st.columns(3)
        with summary_col1:
            st.metric("Total Booked", avail['booked_count'])
        with summary_col2:
            st.metric("Assigned Backups", avail['backup_count'])
        with summary_col3:
            st.metric(
                "Open Spots",
                avail['available_spots'],
                delta="Available" if avail['available_spots'] > 0 else "FULL"
            )

        if avail.get('tba_bookings', 0) > 0:
            st.info(f"📝 TBA Bookings (need assignment): **{avail['tba_bookings']}**")

        if avail.get('aag_reserved', False):
            st.warning("🏛️ **AAG Spot Reserved:** 1 spot held for Allied Arts Guild")

        has_uncertain_stefano = "Stefano" in selected_data and (
            not selected_data["Stefano"] or selected_data["Stefano"].strip() == ""
        )

        if avail['available_spots'] > 0:
            if has_uncertain_stefano and avail['available_spots'] <= 2:
                st.success("✓ Spots available for booking! *")
                st.caption("* Availability depends on Stefano's confirmation")
            else:
                st.success("✓ Spots available for booking!")

            avail_col1, avail_col2 = st.columns(2)
            with avail_col1:
                st.markdown("**Available for Booking:**")
                for dj in avail['available_booking']:
                    st.markdown(f"- {dj}")
            with avail_col2:
                st.markdown("**Available for Backup:**")
                for dj in avail['available_backup']:
                    st.markdown(f"- {dj}")
        else:
            st.error("✗ **FULL** - No spots available")
            if len(avail['available_backup']) > 0:
                st.markdown("**Available for Backup:**")
                for dj in avail['available_backup']:
                    st.markdown(f"- {dj}")

        # Venue inquiries
        if venue_info and venue_info.get('not_booked'):
            st.markdown("---")
            st.markdown("#### 📋 Venue Inquiries (Not Booked)")
            st.warning(", ".join(venue_info['not_booked']))

        # Cache info
        cache_info = get_cache_info()
        if cache_info:
            st.markdown("---")
            age = cache_info['age_minutes']
            cache_time = cache_info['cache_time']
            if age == 0 or cache_time == 'Just now':
                st.info("ℹ️ **Gig database:** Fresh data (just fetched)")
            elif age < 5:
                st.info(f"ℹ️ **Gig database:** Cached from {cache_time} ({age} min ago) - Fresh!")
            else:
                st.info(f"ℹ️ **Gig database:** Cached from {cache_time} ({age} min ago)")
                st.caption("💡 Click 🔄 Refresh button to fetch fresh data")


# ── Tab: Date Range Query ─────────────────────────────────────────────────────

def tab_date_range(service, spreadsheet, spreadsheet_id):
    """Query availability across a date range."""

    with st.form("range_form", border=False):
        col1, col2, col3 = st.columns([2, 1, 1])
        with col1:
            start_text, end_text = range_boxes("range")
        with col2:
            day_filter = st.selectbox("Day Filter", ["All Days", "Saturday", "Sunday", "Weekend", "Weekday"], key="range_filter")
        with col3:
            st.write("")  # spacer
            st.write("")
            search = st.form_submit_button("Search", type="primary")

    if search:
        try:
            year, start_date, end_date = same_year_range(*typed_range(start_text, end_text))
        except ValueError as e:
            st.error(str(e))
            return

        df = day_filter if day_filter != "All Days" else None

        with st.spinner('Fetching data...'):
            all_data = get_bulk_availability_data(year, service, spreadsheet, spreadsheet_id, start_date, end_date)

        if all_data is None:
            st.error(f"Error fetching data from {year} sheet.")
            return

        results = []
        for date_info in all_data:
            date_obj = date_info['date_obj']
            day_name = calendar.day_name[date_obj.weekday()]
            include = True

            if df:
                df_lower = df.lower()
                if df_lower == "weekend":
                    include = date_obj.weekday() >= 5
                elif df_lower == "weekday":
                    include = date_obj.weekday() < 5
                else:
                    include = day_name.lower() == df_lower

            if include:
                avail_spots = date_info['availability']['available_spots']
                available_djs = list(date_info['availability']['available_booking'])
                # Add Stefano MAYBE
                sv = date_info['selected_data'].get('Stefano', '')
                sc = str(sv).replace(" (BOLD)", "").strip() if sv else ""
                if not sc and 'Stefano' not in available_djs:
                    available_djs.append('Stefano [MAYBE]')
                results.append({
                    'date': date_info['date'],
                    'spots': avail_spots,
                    'djs': available_djs,
                })

        st.markdown("---")
        st.markdown(f"**{len(results)} dates** in range {range_label(start_date, end_date)}")

        if not results:
            st.info("No dates found matching criteria.")
        else:
            for r in results:
                dj_list = f" ({', '.join(r['djs'])})" if r['djs'] else ""
                if r['spots'] == 0:
                    st.markdown(f":red[{r['date']}: {r['spots']} spot(s) available{dj_list}]")
                elif r['spots'] == 1:
                    st.markdown(f":orange[{r['date']}: {r['spots']} spot(s) available{dj_list}]")
                else:
                    st.markdown(f":green[{r['date']}: {r['spots']} spot(s) available{dj_list}]")


# ── Tab: Min Availability ─────────────────────────────────────────────────────

def tab_min_availability(service, spreadsheet, spreadsheet_id):
    """Find dates with minimum available spots."""

    with st.form("min_form", border=False):
        col1, col2, col3, col4 = st.columns([2, 0.7, 1, 1])
        with col1:
            start_text, end_text = range_boxes("min")
        with col2:
            min_spots = st.number_input("Min Spots", min_value=0, max_value=5, value=1, key="min_spots")
        with col3:
            day_filter = st.selectbox("Day Filter", ["All Days", "Saturday", "Sunday", "Weekend", "Weekday"], key="min_filter")
        with col4:
            st.write("")
            st.write("")
            search = st.form_submit_button("Search", type="primary")

    if search:
        try:
            year, start_date, end_date = same_year_range(*typed_range(start_text, end_text))
        except ValueError as e:
            st.error(str(e))
            return

        df = day_filter if day_filter != "All Days" else None

        with st.spinner('Fetching data...'):
            all_data = get_bulk_availability_data(year, service, spreadsheet, spreadsheet_id, start_date, end_date)

        if all_data is None:
            st.error(f"Error fetching data from {year} sheet.")
            return

        results = []
        for date_info in all_data:
            date_obj = date_info['date_obj']
            day_name = calendar.day_name[date_obj.weekday()]
            include = True

            if df:
                df_lower = df.lower()
                if df_lower == "weekend":
                    include = date_obj.weekday() >= 5
                elif df_lower == "weekday":
                    include = date_obj.weekday() < 5
                else:
                    include = day_name.lower() == df_lower

            if include:
                avail_spots = date_info['availability']['available_spots']
                if avail_spots >= min_spots:
                    available_djs = list(date_info['availability']['available_booking'])
                    sv = date_info['selected_data'].get('Stefano', '')
                    sc = str(sv).replace(" (BOLD)", "").strip() if sv else ""
                    if not sc and 'Stefano' not in available_djs:
                        available_djs.append('Stefano [MAYBE]')
                    results.append({
                        'date': date_info['date'],
                        'spots': avail_spots,
                        'djs': available_djs,
                    })

        st.markdown("---")
        st.markdown(f"**{len(results)} dates** with {min_spots}+ spot(s) in range {range_label(start_date, end_date)}")

        if not results:
            st.info("No dates found matching criteria.")
        else:
            for r in results:
                dj_list = f" ({', '.join(r['djs'])})" if r['djs'] else ""
                if r['spots'] == 1:
                    st.markdown(f":orange[{r['date']}: {r['spots']} spot(s) available{dj_list}]")
                else:
                    st.markdown(f":green[{r['date']}: {r['spots']} spot(s) available{dj_list}]")


# ── Tab: DJ Availability ──────────────────────────────────────────────────────

def tab_dj_availability(service, spreadsheet, spreadsheet_id):
    """Check a specific DJ's availability across a date range."""

    with st.form("dj_form", border=False):
        col1, col2, col3 = st.columns([2, 1, 1])
        with col1:
            start_text, end_text = range_boxes("dj")
        with col2:
            # Stephanie has a Matrix column in both 2026 and 2027 (get_columns_for_year).
            dj_names = ["Henry", "Woody", "Paul", "Stefano", "Felipe", "Stephanie"]
            dj_name = st.selectbox("DJ", dj_names, key="dj_select")
        with col3:
            st.write("")
            st.write("")
            search = st.form_submit_button("Search", type="primary")

    if search:
        auto_clear_stale_cache(60)

        try:
            year, start_date, end_date = same_year_range(*typed_range(start_text, end_text))
        except ValueError as e:
            st.error(str(e))
            return

        with st.spinner(f'Checking {dj_name} availability...'):
            all_data = get_bulk_availability_data(year, service, spreadsheet, spreadsheet_id, start_date, end_date)

        if all_data is None:
            st.error(f"Error fetching data from {year} sheet.")
            return

        available_dates = []
        booked_date_infos = []
        backup_dates = []

        for date_info in all_data:
            if dj_name not in date_info['selected_data']:
                continue
            value = date_info['selected_data'][dj_name]
            is_bold = date_info['bold_status'].get(dj_name, False)
            bucket = dj_range_bucket(dj_name, value, date_info['date_obj'], year, is_bold)
            if bucket == "booked":
                booked_date_infos.append(date_info)
            elif bucket == "backup":
                backup_dates.append(date_info['date'])
            elif bucket == "maybe":
                available_dates.append(f"{date_info['date']} [MAYBE]")
            elif bucket == "available":
                available_dates.append(date_info['date'])

        # Look up venues for booked dates
        booked_dates = []
        if booked_date_infos:
            for date_info in booked_date_infos:
                month_day = date_info['date_obj'].strftime("%m-%d")
                gig_bk = get_gig_database_bookings(year, month_day)
                assigned = gig_bk.get('assigned', {})
                if dj_name in assigned:
                    venue = assigned[dj_name].get('venue', '')
                    booked_dates.append(f"{date_info['date']} ({venue})" if venue else date_info['date'])
                else:
                    booked_dates.append(date_info['date'])

        st.markdown("---")
        st.subheader(f"🎧 {dj_name} — {year}")
        st.markdown(f"Date range: {range_label(start_date, end_date)}")

        st.markdown("---")
        st.markdown(f":green[**AVAILABLE FOR BOOKING ({len(available_dates)} dates):**]")
        if available_dates:
            for d in available_dates:
                st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{d}")
        else:
            st.markdown("&nbsp;&nbsp;&nbsp;&nbsp;*None*")

        st.markdown(f":red[**BOOKED ({len(booked_dates)} dates):**]")
        if booked_dates:
            for d in booked_dates:
                st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{d}")
        else:
            st.markdown("&nbsp;&nbsp;&nbsp;&nbsp;*None*")

        st.markdown(f":blue[**BACKUP ({len(backup_dates)} dates):**]")
        if backup_dates:
            for d in backup_dates:
                st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{d}")
        else:
            st.markdown("&nbsp;&nbsp;&nbsp;&nbsp;*None*")


# ── Tab: Fully Booked Dates ──────────────────────────────────────────────────

def tab_fully_booked(service, spreadsheet, spreadsheet_id):
    """List all fully booked dates in a range."""

    jan_1 = date(default_date().year, 1, 1)
    with st.form("booked_form", border=False):
        col1, col2 = st.columns([2, 1])
        with col1:
            start_text, end_text = range_boxes("booked", start_placeholder=f"blank = {jan_1:%m-%d-%y}")
        with col2:
            st.write("")
            st.write("")
            search = st.form_submit_button("Search", type="primary")

    if search:
        try:
            year, start_date, end_date = same_year_range(
                *typed_range(start_text, end_text, blank_start=jan_1))
        except ValueError as e:
            st.error(str(e))
            return

        with st.spinner('Scanning for fully booked dates...'):
            fully_booked = get_fully_booked_dates(year, service, spreadsheet, spreadsheet_id, start_date, end_date)

        if fully_booked is None:
            st.error(f"Error fetching data from {year} sheet.")
            return

        st.markdown("---")

        if not fully_booked:
            st.success("No fully booked dates found in this range!")
            return

        st.markdown(f":red[**Found {len(fully_booked)} fully booked date(s):**]")

        for booking in fully_booked:
            with st.expander(f"🚫 {booking['date']}", expanded=True):
                if booking.get('booked_djs'):
                    st.markdown(f":red[**Booked:** {', '.join(booking['booked_djs'])}]")

                tba = booking['availability']['tba_bookings']
                if tba > 0:
                    st.markdown(f":red[**TBA Bookings:** {tba}]")

                if booking.get('aag_status'):
                    aag = booking['aag_status']
                    if 'reserved' in aag.lower():
                        st.markdown(f":red[**AAG:** {aag}]")
                    else:
                        st.markdown(f"**AAG:** {aag}")

                if booking.get('backup_assigned'):
                    st.markdown(f":blue[**Backup Assigned:** {', '.join(booking['backup_assigned'])}]")

                if booking.get('available_to_book'):
                    st.markdown(f":green[**Available to Book:** {', '.join(booking['available_to_book'])}]")

                if not booking.get('backup_assigned') and booking.get('available_to_backup'):
                    st.markdown(f"**Available to Backup:** {', '.join(booking['available_to_backup'])}")

        st.markdown("---")
        st.caption("💡 Review your open inquiries for these dates to notify couples.")
        st.caption("[MAYBE] = Stefano blank cell — may be available if asked.")


def tab_turned_away(client):
    """Tab 6: Turned-away inquiries for a specific date."""
    st.subheader("Turned-Away Inquiries")
    st.caption("Search for inquiries where we were full on a specific date.")

    col1, col2 = st.columns([1, 3])
    with col1:
        with st.form("turned_away_form", border=False):
            typed = date_box("Date", "turned_away_date")
            search = st.form_submit_button("Search")

    if search:
        try:
            picked = parse_typed_date(typed)
        except ValueError as e:
            st.error(str(e))
            return
        year, month_day = sheet_and_month_day(picked)
        shown = date_heading(picked)

        with st.spinner("Searching inquiry tracker..."):
            results = get_full_inquiries_for_date(month_day, client, year=int(year))

        if results:
            st.markdown(f"Found **{len(results)}** turned-away inquiry(ies) for {shown}:")
            for i, r in enumerate(results, 1):
                tier = r.get('tier', 3)
                age = r.get('inquiry_age_label', '')
                age_str = f" ({age})" if age else ""

                if tier == 1:
                    tag = ":green[REACH OUT]"
                    venue_color = f":green[**{i}. {r['venue']}**]"
                elif tier == 2:
                    tag = ":orange[MAYBE]"
                    venue_color = f":orange[**{i}. {r['venue']}**]"
                else:
                    tag = "STALE"
                    venue_color = f"~~{i}. {r['venue']}~~"

                with st.container():
                    st.markdown(f"{venue_color} {tag}")
                    col_a, col_b = st.columns(2)
                    with col_a:
                        st.caption(f"Inquiry: {r['inquiry_date']}{age_str}")
                    with col_b:
                        st.caption(f"Decision: {r['decision_date']}")
                    st.divider()
        else:
            st.info(f"No turned-away inquiries found for {shown}.")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    st.title("🎵 DJ Availability Checker")

    with st.sidebar:
        st.markdown("### 🎨 Status Colors")
        st.markdown(
            f"{html_color('green', 'Green')} = Available to book<br>"
            f"{html_color('blue', 'Blue')} = Can backup<br>"
            f"{html_color('red', 'Red')} = Booked / full<br>"
            f"{html_color('amber', 'Amber')} = Setup &mdash; primary (committed)<br>"
            f"{html_color('violet', 'Violet')} = Setup &mdash; helper (could take a paying event)<br>"
            f"{html_color('gold', 'Gold')} = Inquiries (not booked)<br>"
            f"{html_color('yellow', 'Yellow')} = Maybe / warnings<br>"
            f"{html_color('dim', 'Gray')} = Out / not available",
            unsafe_allow_html=True,
        )

        st.markdown("---")
        st.markdown("### ✨ Features")
        st.markdown("""
        - **Venue Names** from gig database
        - **Nearby Bookings** (±3 days)
        - **Venue Inquiries** tracking
        - **AAG Reserved** spots
        - **Stefano [MAYBE]** indicators
        - **Unknown status** warnings
        """)

    # Get sheets connection
    service, spreadsheet, spreadsheet_id, client = get_sheets_connection()

    # Tabs for each query type
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "📅 Check Date",
        "📊 Date Range",
        "🔍 Min. Availability",
        "🎧 DJ Availability",
        "🚫 Fully Booked",
        "📋 Turned Away",
    ])

    with tab1:
        tab_check_date(service, spreadsheet, spreadsheet_id, client)

    with tab2:
        tab_date_range(service, spreadsheet, spreadsheet_id)

    with tab3:
        tab_min_availability(service, spreadsheet, spreadsheet_id)

    with tab4:
        tab_dj_availability(service, spreadsheet, spreadsheet_id)

    with tab5:
        tab_fully_booked(service, spreadsheet, spreadsheet_id)

    with tab6:
        tab_turned_away(client)


if __name__ == "__main__":
    main()
