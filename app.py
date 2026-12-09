import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from io import BytesIO
import json
import re
import hashlib
from threading import RLock
import gspread
import streamlit.components.v1 as components
from google.oauth2.service_account import Credentials
from openpyxl import load_workbook

st.set_page_config(page_title="한영외고 야자 대시보드", page_icon="🏫", layout="wide",
                   initial_sidebar_state="collapsed")

st.markdown("""
<style>
    .block-container, [data-testid="stMainBlockContainer"] {
        padding-top: 0.75rem !important; padding-bottom: 1rem !important;
    }
    [data-testid="stHeader"] { display: none; }
    .section-title { margin-top: 10px !important; }
    html, body, [class*="css"] { font-family: 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif; }
    [data-testid="metric-container"] {
        background: white; border: 1px solid #e5e7eb;
        border-radius: 16px; padding: 16px 20px;
        box-shadow: 0 2px 8px rgba(0,0,0,0.06);
    }
    [data-testid="metric-container"] label { color: #6b7280; font-size: 13px; }
    [data-testid="metric-container"] [data-testid="stMetricValue"] {
        font-size: 2rem; font-weight: 700; color: #1d3a6e;
    }
    .section-title {
        font-size: 1.15rem; font-weight: 700; color: #1d3a6e;
        margin: 20px 0 10px; padding-bottom: 6px;
        border-bottom: 2px solid #2d7ef7;
    }
    .top3-card {
        background: linear-gradient(135deg, #eff4ff, #f5f0ff);
        border: 1px solid #dde8ff; border-radius: 16px;
        padding: 14px 18px; margin-bottom: 10px;
    }
    .gold   { border-left: 4px solid #f59e0b; }
    .silver { border-left: 4px solid #94a3b8; }
    .bronze { border-left: 4px solid #b45309; }
    .empty-state {
        text-align: center; padding: 32px 20px;
        color: #9ca3af; background: #f9fafb;
        border-radius: 12px; margin: 8px 0; font-size: 0.9rem;
    }
    .seat-board { overflow:auto; padding:12px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:16px; }
    .seat-grid { display:grid; gap:3px; min-width:980px; }
    .seat { min-width:42px; min-height:31px; padding:3px 4px; border-radius:5px; text-decoration:none !important;
            display:flex; flex-direction:column; justify-content:center; align-items:center; line-height:1.05;
            font-size:10px; font-weight:700; box-sizing:border-box; color:#334155 !important; }
    .seat small { font-size:8px; font-weight:600; opacity:.82; margin-top:2px; }
    .seat-green { background:#dcfce7; border:2px solid #22c55e; color:#166534 !important; }
    .seat-red { background:#fee2e2; border:2px solid #ef4444; color:#991b1b !important; }
    .seat-orange { background:#ffedd5; border:2px solid #f97316; color:#9a3412 !important; }
    .seat-neutral { background:#f1f5f9; border:1px solid #cbd5e1; color:#64748b !important; }
    .seat-free { background:#fff; border:3px solid #ef4444; }
    .seat-free.seat-green { background:#dcfce7; border-color:#ef4444; box-shadow:inset 0 0 0 2px #22c55e; }
    .seat-free.seat-orange { background:#ffedd5; border-color:#ef4444; box-shadow:inset 0 0 0 2px #f97316; }
    .seat-unavailable { color:#94a3b8 !important; border:1px solid #94a3b8;
        background:repeating-linear-gradient(135deg,#e2e8f0,#e2e8f0 5px,#f8fafc 5px,#f8fafc 10px); }
    .seat-selected { outline:3px solid #2563eb; outline-offset:2px; }
    .legend { display:flex; gap:12px; flex-wrap:wrap; align-items:center; font-size:12px; color:#475569; margin:8px 0 14px; }
    .legend-dot { width:13px; height:13px; border-radius:4px; display:inline-block; margin-right:4px; vertical-align:-2px; }
    #MainMenu, footer, [data-testid="stHeader"] { visibility: hidden; }
</style>
""", unsafe_allow_html=True)

# ── 유틸 ─────────────────────────────────────────────
def empty_state(msg="데이터가 없습니다."):
    st.markdown(f'<div class="empty-state">📭 {msg}</div>', unsafe_allow_html=True)

def safe_int(v):
    try: return int(float(v))
    except: return None

def is_valid(v):
    return v is not None and str(v) not in ['미지정', '', 'nan', 'None']

def get_week_range(offset=0):
    today = now_kst().date()
    mon   = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    return mon, mon + timedelta(days=6)

def make_label(g, k):
    gi, ki = safe_int(g), safe_int(k)
    if gi and ki: return f"{gi}-{ki}반"
    return "미확인"

MEDALS = ['🥇','🥈','🥉']
SCOPES = ["https://www.googleapis.com/auth/spreadsheets",
          "https://www.googleapis.com/auth/drive.readonly"]

KST = ZoneInfo("Asia/Seoul")

def now_kst():
    return datetime.now(KST)

def normalize_student_id(row):
    if is_valid(row.get('학번')):
        return str(safe_int(row.get('학번')))
    g, k, n = safe_int(row.get('학년')), safe_int(row.get('반')), safe_int(row.get('번호'))
    return str(g * 10000 + k * 100 + n) if g and k and n else ''

def normalize_seat(v):
    return str(v).strip().upper().replace(' ', '') if is_valid(v) else ''

def find_seat_column(columns):
    """출석 시트의 좌석/좌석번호/선택 좌석 등 다양한 열 제목을 찾는다."""
    names = [str(c).strip() for c in columns]
    if '좌석' in names:
        return '좌석'
    for name in names:
        compact = re.sub(r'[\s_\-()]', '', name).lower()
        if '좌석' in compact or 'seat' in compact:
            return name
    return None

@st.cache_data(ttl=300)
def load_optional_sheet(key, ws_name):
    try:
        creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=SCOPES)
        ws = gspread.authorize(creds).open_by_key(key).worksheet(ws_name)
        records = ws.get_all_records()
        if not records:
            return pd.DataFrame()
        df = pd.DataFrame(records)
        df.columns = df.columns.astype(str).str.strip()
        return df
    except gspread.WorksheetNotFound:
        return pd.DataFrame()
    except Exception:
        return pd.DataFrame()

def border_is_thick(cell):
    return any(side.style in ('medium','thick') for side in
               (cell.border.left, cell.border.right, cell.border.top, cell.border.bottom))

def parse_setup_files(participation_file, seating_file):
    """원본 엑셀을 비공개 Google Sheet에 저장할 정규화 표로 변환한다."""
    pw = load_workbook(BytesIO(participation_file.getvalue()), data_only=True)
    student_map = {}
    for grade_name in ('1학년','2학년','3학년'):
        if grade_name not in pw.sheetnames:
            continue
        ws = pw[grade_name]
        grade = int(grade_name[0])
        for r in range(4, ws.max_row + 1):
            sid, name = ws.cell(r,2).value, ws.cell(r,3).value
            if not isinstance(sid, (int,float)) or not name:
                continue
            sid = str(int(sid))
            item = {'학번':sid, '성명':str(name).strip(), '학년':grade,
                    '반':safe_int(sid[1:3]), '번호':safe_int(sid[3:5])}
            for c, day in zip(range(4,9), '월화수목금'):
                item[day] = 1 if ws.cell(r,c).value not in (None,'',0) else 0
            # 원본에 같은 학번이 여러 번 있으면 마지막(최종 수정) 행을 사용한다.
            student_map[sid] = item

    sw = load_workbook(BytesIO(seating_file.getvalue()), data_only=True)
    seat_pattern = re.compile(r'^[A-Z]-\d+$')
    seats, seen = [], set()
    for ws in sw.worksheets:
        floor = '1학년 2층' if '2층' in ws.title else '2·3학년 4층'
        for row in ws.iter_rows():
            for cell in row:
                raw = cell.value
                if not isinstance(raw, str) or not seat_pattern.match(raw.strip()):
                    continue
                seat = raw.strip().upper()
                right = ws.cell(cell.row, cell.column + 1)
                sid = str(int(right.value)) if isinstance(right.value,(int,float)) and 10000 <= right.value < 40000 else ''
                diagonal = bool(cell.border.diagonalUp or cell.border.diagonalDown or
                                right.border.diagonalUp or right.border.diagonalDown)
                thick = border_is_thick(cell) or border_is_thick(right)
                if diagonal: seat_type = '사용불가'
                elif sid: seat_type = '지정석'
                elif thick: seat_type = '자유석'
                else: continue
                key = (floor, seat)
                if key in seen: continue
                seen.add(key)
                prefix = seat.split('-')[0]
                room = ('내실 E' if prefix == 'E' else '외실 G·H') if '4층' in floor else f'1학년 {prefix}구역'
                seats.append({'층':floor, '공간':room, '좌석':seat, '행':cell.row, '열':cell.column,
                              '좌석유형':seat_type, '지정학번':sid})
    return pd.DataFrame(student_map.values()), pd.DataFrame(seats)

def replace_worksheet(key, title, df):
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=SCOPES)
    book = gspread.authorize(creds).open_by_key(key)
    try:
        ws = book.worksheet(title); ws.clear()
    except gspread.WorksheetNotFound:
        ws = book.add_worksheet(title=title, rows=max(100, len(df)+10), cols=max(12, len(df.columns)+2))
    values = [df.columns.tolist()] + df.fillna('').astype(str).values.tolist()
    ws.update(values=values, range_name='A1')

def setup_data_ui(key):
    with st.expander('⚙️ 좌석판 초기 데이터 설정', expanded=False):
        st.caption('원본 엑셀은 GitHub에 저장되지 않고 비공개 Google Sheet에 정규화하여 저장됩니다.')
        configured_pin = str(st.secrets.get('supervisor_pin', '')).strip()
        if not configured_pin:
            st.info('Streamlit secrets에 supervisor_pin을 설정하면 이곳에서 원본 엑셀을 등록할 수 있습니다.')
            return
        entered = st.text_input('감독교사 PIN', type='password', key='setup_pin')
        if entered != configured_pin: return
        p_file = st.file_uploader('야간 자기주도학습 참여조사', type=['xlsx'], key='participation_upload')
        s_file = st.file_uploader('자기주도학습 좌석배치표', type=['xlsx'], key='seating_upload')
        if st.button('좌석판 데이터 등록', disabled=not (p_file and s_file), type='primary'):
            try:
                students, seats = parse_setup_files(p_file, s_file)
                replace_worksheet(key, '야자신청', students)
                replace_worksheet(key, '좌석설정', seats)
                st.cache_data.clear()
                st.success(f'등록 완료: 학생 {len(students)}명 · 좌석 {len(seats)}석')
                st.rerun()
            except Exception as e:
                st.error(f'등록 실패: {e}')


def parse_attendance_values(values):
    if not values: return pd.DataFrame()
    raw_headers = [str(v).strip() for v in values[0]]
    used, keep_indices, headers = {}, [], []
    for idx, header in enumerate(raw_headers):
        if not header:
            continue
        used[header] = used.get(header, 0) + 1
        unique_header = header if used[header] == 1 else f"{header}_{used[header]}"
        keep_indices.append(idx)
        headers.append(unique_header)
    if not keep_indices: return pd.DataFrame()
    rows = []
    for row in values[1:]:
        normalized = [row[i] if i < len(row) else '' for i in keep_indices]
        if any(str(v).strip() for v in normalized):
            rows.append(normalized)
    if not rows: return pd.DataFrame(columns=headers)
    df = pd.DataFrame(rows, columns=headers)
    seat_col = find_seat_column(df.columns)
    if seat_col and seat_col != '좌석':
        df['좌석'] = df[seat_col]
    if '날짜' in df.columns:
        df['날짜'] = pd.to_datetime(df['날짜'], format='mixed', errors='coerce')
        df = df.dropna(subset=['날짜'])
        df['날짜'] = df['날짜'].dt.normalize()
        df['요일'] = df['날짜'].dt.dayofweek.map({0:'월',1:'화',2:'수',3:'목',4:'금',5:'토',6:'일'})
    for col in ['학년','반','번호']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')
    # ★ 핵심: '2~3교시' → '3교시' 로 통일
    if '교시' in df.columns:
        df['교시'] = df['교시'].str.strip().replace('2~3교시', '3교시')
    def get_dept(k):
        try:
            n = int(k)
            if n<=2:  return '중국어과'
            if n<=4:  return '일본어과'
            if n<=6:  return '독일어과'
            if n<=8:  return '프랑스어과'
            if n<=10: return '스페인어과'
        except: pass
        return '기타'
    if '반' in df.columns:
        df['어학과'] = df['반'].apply(get_dept)
    df.attrs['loaded_at'] = now_kst().strftime('%Y/%m/%d %H:%M:%S')
    return df

@st.cache_resource(ttl=1800)
def attendance_connection(key):
    creds = Credentials.from_service_account_info(st.secrets['gcp_service_account'], scopes=SCOPES)
    ws = gspread.authorize(creds).open_by_key(key).worksheet('출석기록')
    # requests.Session is shared by gspread: serialize calls across sessions.
    return ws, RLock()

def read_attendance_ranges(key, ranges):
    ws, lock = attendance_connection(key)
    with lock:
        return ws.batch_get(ranges)

def frame_signature(frame):
    # Source-fetch timestamps live in attrs and intentionally do not affect this.
    return hashlib.sha256(frame.to_json(orient='split', date_format='iso').encode()).hexdigest()

def board_signature(frame, day, period):
    scoped = frame
    if '날짜' in scoped.columns:
        scoped = scoped[scoped['날짜'].eq(pd.Timestamp(day))]
    if '교시' in scoped.columns:
        scoped = scoped[scoped['교시'].astype(str).eq(period)]
    order = [c for c in ['날짜', '교시', '이메일'] if c in scoped.columns]
    if order:
        scoped = scoped.sort_values(order, kind='stable')
    return frame_signature(scoped.reset_index(drop=True))

ATTENDANCE_HEADERS = ['날짜','교시','좌석번호','이메일','시간','학년','반','번호','이름']

def read_pending_log(key):
    ws, lock = attendance_connection(key)
    with lock:
        # One bounded-width values request; no worksheet metadata lookup per poll.
        return ws.client.values_get(ws.spreadsheet_id, "'출석로그'!A1:F").get('values', [])

def merge_board_attendance(official, log_values, students, day):
    """Read-only union for supervision. Never writes to reward/statistics records."""
    target = pd.Timestamp(day)
    roster = {}
    if not students.empty and {'이메일','학년','반','번호'}.issubset(students.columns):
        for _, student in students.iterrows():
            email = str(student['이메일']).strip().lower()
            if email:
                roster[email] = student
    pending_rows, unmatched, invalid = [], 0, 0
    if log_values:
        headers = [str(v).strip() for v in log_values[0]]
        if headers[:5] not in (['날짜','교시','좌석','이메일','시간'], ['날짜','교시키','좌석','이메일','시간']):
            raise ValueError('출석로그 열 구성이 변경되었습니다.')
        for row in log_values[1:]:
            if not any(str(x).strip() for x in row):
                continue
            if len(row) < 5:
                invalid += 1
                continue
            raw_day = row[0]
            if isinstance(raw_day, (int, float)):
                date = pd.to_datetime(raw_day, unit='D', origin='1899-12-30', errors='coerce')
            else:
                date = pd.to_datetime(str(raw_day), errors='coerce')
            if pd.isna(date):
                invalid += 1
                continue
            if date.normalize() != target:
                continue
            raw_period = str(row[5] if len(row) > 5 and row[5] else row[1]).strip()
            period = {'P1':'1교시', 'P3':'3교시', '2~3교시':'3교시'}.get(raw_period, raw_period)
            email = str(row[3]).strip().lower()
            seat = normalize_seat(row[2])
            if period not in ('1교시','3교시') or not email or not seat:
                invalid += 1
                continue
            student = roster.get(email)
            if student is None or not all(safe_int(student.get(c)) for c in ['학년','반','번호']):
                unmatched += 1
                continue
            raw_time = row[4]
            if isinstance(raw_time, (int, float)):
                seconds = round((raw_time % 1) * 86400) % 86400
                time = f'{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}'
            else:
                time = str(raw_time).strip()
                parsed_time = pd.to_datetime(time, format='%H:%M:%S', errors='coerce')
                if pd.isna(parsed_time):
                    invalid += 1
                    continue
                time = parsed_time.strftime('%H:%M:%S')
            pending_rows.append([date.strftime('%Y-%m-%d'), period, seat, email, time,
                                 student['학년'], student['반'], student['번호'], student.get('이름','')])
    if pending_rows and not roster:
        raise ValueError('학생목록을 불러올 수 없습니다.')
    pending = parse_attendance_values([ATTENDANCE_HEADERS] + pending_rows)
    frames = [d for d in (official, pending) if not d.empty]
    combined = pd.concat(frames, ignore_index=True) if frames else parse_attendance_values([ATTENDANCE_HEADERS])
    if not combined.empty:
        if not {'날짜','교시','이메일'}.issubset(combined.columns):
            raise ValueError('출석기록 열 구성이 변경되었습니다.')
        combined = combined[combined['날짜'].eq(target)].copy()
        combined['이메일'] = combined['이메일'].fillna('').astype(str).str.strip().str.lower()
        combined = combined[combined['이메일'].ne('')]
        # Final records take precedence; pending copies vanish harmlessly after transfer.
        official_keys = set(zip(official.get('날짜', []), official.get('교시', []),
                                official.get('이메일', pd.Series(dtype=str)).astype(str).str.strip().str.lower()))
        pending_keys = set(zip(pending.get('날짜', []), pending.get('교시', []), pending.get('이메일', [])))
        combined = combined.drop_duplicates(['날짜','교시','이메일'], keep='first').reset_index(drop=True)
        pending_count = len(pending_keys - official_keys)
    else:
        pending_count = 0
    combined.attrs.update(loaded_at=now_kst().strftime('%Y/%m/%d %H:%M:%S'),
                          pending_count=pending_count, unmatched_pending=unmatched, invalid_pending=invalid)
    return combined

@st.cache_data(ttl=300, max_entries=8)
def live_day_start(key, day):
    # Read just the date column to locate the first matching row. No fixed tail
    # length: even unusually busy days and unsorted backfilled rows are included.
    dates = read_attendance_ranges(key, ['A:A'])[0]
    parsed = pd.to_datetime(pd.Series([row[0] if row else '' for row in dates[1:]], dtype=str),
                            format='mixed', errors='coerce').dt.normalize()
    matches = parsed.index[parsed.eq(pd.Timestamp(day))]
    if len(matches):
        return int(matches[0]) + 2
    return max(2, len(dates) + 1)

@st.cache_data(ttl=10, max_entries=16)
def load_live_attendance(key, day):
    # Read the queue FIRST, then final attendance. The processor commits final
    # rows before clearing the queue, so a normal transfer between these reads
    # is covered by at least one source. Reversing this order can miss a transfer.
    pending_values = read_pending_log(key)
    start = live_day_start(key, day)
    # Open-ended range includes newly appended check-ins without row-count metadata.
    header, rows = read_attendance_ranges(key, ['A1:I1', f'A{start}:I'])
    if not header or not {'날짜','교시','이메일'}.issubset(str(v).strip() for v in header[0]):
        raise ValueError('출석기록 열 구성을 확인할 수 없습니다.')
    frame = parse_attendance_values(list(header) + list(rows))
    if '날짜' in frame.columns:
        frame = frame[frame['날짜'].eq(pd.Timestamp(day))].copy()
    students = load_student_list(key)
    if len(pending_values) > 1 and (students.empty or not {'이메일','학년','반','번호'}.issubset(students.columns)):
        raise ValueError('학생목록 조회 실패: 대기 로그를 확인할 수 없습니다.')
    return merge_board_attendance(frame, pending_values, students, day)

def merge_manual_attendance(frame, values, students):
    """Add dated second-semester manual attendance without replacing QR records."""
    if len(values) < 3 or students.empty:
        return frame

    sessions = {}
    for index, header in enumerate(values[1][3:], start=3):
        match = re.fullmatch(r'\s*(\d{1,2})월\s*(\d{1,2})일\s*', header)
        if match and index < len(values[0]) and values[0][index].strip() == '1,3교시':
            month, day = map(int, match.groups())
            date = pd.Timestamp(year=2026, month=month, day=day)
            sessions[index] = [(date, '1교시'), (date, '3교시')]
        elif re.sub(r'\s+', '', header) == '10월21일~11월6일':
            sessions[index] = [
                (date, '1교시') for date in pd.bdate_range('2026-10-21', '2026-11-06')
            ]
            sessions[index].append((pd.Timestamp('2026-11-06'), '3교시'))

    roster = {normalize_student_id(student): student for student in students.to_dict('records')}
    seen = {
        (row['날짜'], row['교시'], normalize_student_id(row))
        for row in frame.to_dict('records')
    }
    rows = []
    for row in values[2:]:
        student_id = str(safe_int(row[1])) if len(row) > 1 else ''
        student = roster.get(student_id)
        if not student:
            continue
        for index, date_periods in sessions.items():
            if index >= len(row) or row[index].strip() != '1':
                continue
            for day, period in date_periods:
                attendance_key = (day, period, student_id)
                if attendance_key in seen:
                    continue
                seen.add(attendance_key)
                rows.append([
                    day.strftime('%Y-%m-%d'), period, '', student['이메일'], '',
                    student['학년'], student['반'], student['번호'], student['이름'],
                    '수기 출석',
                ])

    if not rows:
        return frame
    manual = parse_attendance_values([ATTENDANCE_HEADERS + ['출석구분']] + rows)
    combined = pd.concat([frame, manual], ignore_index=True)
    combined.attrs.update(frame.attrs)
    return combined


@st.cache_data(ttl=300)
def load_data(key, ws_name):
    try:
        creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=SCOPES)
        spreadsheet = gspread.authorize(creds).open_by_key(key)
        ws = spreadsheet.worksheet(ws_name)
        # 과거 시트에는 우측의 빈 열 제목이 여러 개 남아 있을 수 있다.
        # get_all_records()는 중복된 빈 헤더를 오류로 처리하므로 값 전체를 읽고
        # 제목이 있는 열만 골라 DataFrame을 만든다. 시트 숨김 여부와는 무관하다.
        values = ws.get_all_values()
        frame = parse_attendance_values(values)
        if ws_name == '출석기록':
            manual = spreadsheet.worksheet('수기 출석체크(2학기)').get('A1:N')
            frame = merge_manual_attendance(frame, manual, load_student_list(key))
        return frame
    except Exception as e:
        st.error(f"데이터 로드 오류: {type(e).__name__}: {str(e) or '상세 정보 없음'}")
        return pd.DataFrame()

@st.cache_data(ttl=3600)
def load_historical_data(key):
    """전년 비교를 요청했을 때만 작년 시트를 읽고 1시간 캐시한다."""
    return load_data(key, '출석기록_2025')

@st.cache_data(ttl=300)
def load_student_list(key):
    """학생목록 시트 로드 — 같은 스프레드시트 내 '학생목록' 워크시트"""
    try:
        creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=SCOPES)
        ws    = gspread.authorize(creds).open_by_key(key).worksheet("학생목록")
        data  = ws.get_all_records()
        if not data: return pd.DataFrame()
        df = pd.DataFrame(data)
        df.columns = df.columns.str.strip()
        for col in ['학년','반','번호']:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')
        return df
    except Exception as e:
        st.warning(f"학생목록 시트 로드 실패: {type(e).__name__}: {str(e) or '상세 정보 없음'}")
        return pd.DataFrame()

def filter_valid(df):
    if df.empty: return df
    d = df.copy()
    for col in ['학년','반']:
        if col in d.columns:
            d = d[d[col].notna()]
            d = d[d[col].astype(str).str.strip().isin(['미지정','']) == False]
    return d

def filter_period(df, start, end):
    if df.empty or '날짜' not in df.columns: return df
    return df[(df['날짜']>=pd.Timestamp(start)) & (df['날짜']<=pd.Timestamp(end))].copy()

def add_participant_key(df):
    """연도별로 이메일/학번 형식이 달라도 같은 기준으로 고유 참여자를 센다."""
    if df.empty: return df.copy()
    d = df.copy()
    d['_참여자키'] = ''
    for col in ['이메일', '학번']:
        if col in d.columns:
            values = d[col].fillna('').astype(str).str.strip()
            missing = d['_참여자키'].eq('')
            d.loc[missing & values.ne(''), '_참여자키'] = values[missing & values.ne('')]
    fallback_cols = [c for c in ['학년','반','번호','이름'] if c in d.columns]
    if fallback_cols:
        fallback = d[fallback_cols].fillna('').astype(str).agg('|'.join, axis=1)
        d.loc[d['_참여자키'].eq(''), '_참여자키'] = fallback[d['_참여자키'].eq('')]
    return d[d['_참여자키'].ne('')]

def floor_attendance(df, seats):
    """실제 체크인 좌석의 설정으로 층을 판별하고 학생·날짜 중복을 제거한다."""
    d = add_participant_key(df)
    if d.empty:
        return pd.DataFrame(columns=['날짜', '층', '_참여자키'])
    seat_floors = {}
    if not seats.empty and {'좌석', '층'}.issubset(seats.columns):
        for _, row in seats.iterrows():
            floor = str(row['층'])
            label = '2층' if '2층' in floor else '4층' if '4층' in floor else '층 미확인'
            seat_floors[normalize_seat(row['좌석'])] = label
    seat_col = find_seat_column(d.columns)
    d['층'] = d[seat_col].apply(normalize_seat).map(seat_floors).fillna('층 미확인') if seat_col else '층 미확인'
    return d.drop_duplicates(['날짜', '층', '_참여자키'])


def show_floor_attendance(df, seats):
    st.markdown("### 층별 참여 현황")
    if df.empty or '날짜' not in df.columns:
        empty_state('선택 기간에 데이터가 없습니다.')
        return
    attendance = floor_attendance(df, seats)
    dates = sorted(df['날짜'].dropna().unique())
    if not dates:
        return
    labels = ['2층', '4층']
    if attendance['층'].eq('층 미확인').any():
        labels.append('층 미확인')
    st.caption('보고 싶은 층을 체크하세요.')
    floor_options = st.columns(len(labels))
    labels = [
        floor for column, floor in zip(floor_options, labels)
        if column.checkbox(floor, value=True, key=f'attendance_floor_{floor}')
    ]
    if not labels:
        st.info('표시할 층을 하나 이상 체크해 주세요.')
        return
    attendance = attendance[attendance['층'].isin(labels)]
    daily = (attendance.groupby(['날짜', '층'])['_참여자키'].nunique()
             .reindex(pd.MultiIndex.from_product([dates, labels], names=['날짜', '층']), fill_value=0)
             .reset_index(name='학생수'))
    cols = st.columns(len(labels))
    summary = []
    for col, floor in zip(cols, labels):
        rows = attendance[attendance['층'].eq(floor)]
        counts = daily[daily['층'].eq(floor)]['학생수']
        unique = rows['_참여자키'].nunique()
        total = len(rows)
        average = total / len(dates)
        with col:
            st.metric(f'{floor} 참여 학생', f'{unique}명')
            st.caption(f'일평균 {average:.1f}명 · 참여일 {int(counts.gt(0).sum())}/{len(dates)}일 · 누적 {total}명·일')
        summary.append({'층': floor, '참여 학생(명)': unique, '일평균(명)': round(average, 1),
                        '참여일(일)': int(counts.gt(0).sum()), '누적(명·일)': total})
    st.caption('실제 체크인 좌석으로 층을 구분합니다. 같은 날 같은 층의 여러 교시 참여는 1명으로 집계합니다. 일평균은 선택 기간 중 전체 출석 기록이 있는 날짜를 기준으로 하며, 두 층을 이용한 학생은 각 층에 포함됩니다.')
    if '층 미확인' in labels:
        st.caption('좌석이 없거나 좌석설정과 일치하지 않는 기록은 층 미확인으로 표시합니다.')
    fig = px.line(daily, x='날짜', y='학생수', color='층', text='학생수', markers=True,
                  title='선택 기간 층별 일일 참여 인원',
                  color_discrete_map={'2층': '#2d7ef7', '4층': '#f59e0b', '층 미확인': '#94a3b8'})
    fig.update_traces(texttemplate='%{text}명', textposition='top center', cliponaxis=False)
    fig.update_layout(plot_bgcolor='white', paper_bgcolor='white', height=360, margin=dict(t=60, b=30))
    fig.update_yaxes(rangemode='tozero')
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(pd.DataFrame(summary), use_container_width=True, hide_index=True)


def compare_counts(old_df, new_df, group_cols, label_fn=None):
    """두 기간의 고유 참여 학생 수와 증감을 같은 분류 기준으로 합친다."""
    def summarize(d, value_name):
        if d.empty or any(c not in d.columns for c in group_cols):
            return pd.DataFrame(columns=group_cols + [value_name])
        return d.groupby(group_cols, dropna=False)['_참여자키'].nunique().reset_index(name=value_name)
    old_s = summarize(old_df, '2025년')
    new_s = summarize(new_df, '2026년')
    result = old_s.merge(new_s, on=group_cols, how='outer').fillna(0)
    for col in ['2025년','2026년']:
        result[col] = result[col].astype(int)
    result['증감'] = result['2026년'] - result['2025년']
    if label_fn and not result.empty:
        result.insert(0, '구분', result.apply(label_fn, axis=1))
    return result

# ── 기간 필터 컴포넌트 (TAB 2~5 공용) ────────────────
def period_filter_ui(tab_key):
    s_key = f"{tab_key}_start"
    e_key = f"{tab_key}_end"
    today = now_kst().date()
    if s_key not in st.session_state:
        st.session_state[s_key] = today - timedelta(days=today.weekday())
    if e_key not in st.session_state:
        st.session_state[e_key] = today

    st.markdown("""<div style='background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;
    padding:10px 16px;margin-bottom:12px'>
    <span style='font-size:13px;color:#64748b;font-weight:600'>📅 기간 선택</span></div>""",
    unsafe_allow_html=True)

    c1,c2,c3,c4,c5,c6 = st.columns([1,1,1,1,2,1])
    rerun_needed = False
    with c1:
        if st.button("이번 주", key=f"{tab_key}_w0", use_container_width=True):
            s,e = get_week_range(0); st.session_state[s_key]=s; st.session_state[e_key]=e; rerun_needed=True
    with c2:
        if st.button("지난 주", key=f"{tab_key}_w1", use_container_width=True):
            s,e = get_week_range(-1); st.session_state[s_key]=s; st.session_state[e_key]=e; rerun_needed=True
    with c3:
        if st.button("이번 달", key=f"{tab_key}_m0", use_container_width=True):
            st.session_state[s_key]=today.replace(day=1); st.session_state[e_key]=today; rerun_needed=True
    with c4:
        if st.button("전체", key=f"{tab_key}_all", use_container_width=True):
            st.session_state[s_key]=today.replace(year=today.year-1); st.session_state[e_key]=today; rerun_needed=True
    with c5:
        dr = st.date_input("기간", value=(st.session_state[s_key], st.session_state[e_key]),
                           format="YYYY/MM/DD", label_visibility="collapsed", key=f"{tab_key}_dr")
        if isinstance(dr,(list,tuple)) and len(dr)==2:
            st.session_state[s_key]=dr[0]; st.session_state[e_key]=dr[1]
    with c6:
        if st.button("🔄", key=f"{tab_key}_ref", use_container_width=True, help="새로고침"):
            st.cache_data.clear(); rerun_needed=True
    if rerun_needed: st.rerun()
    return st.session_state[s_key], st.session_state[e_key]


# ── 개선 의견: 출석 데이터와 별도 워크시트에 저장 ──────────
FEEDBACK_HEADERS = ['등록일시', '화면', '작성자', '의견']


def feedback_worksheet(key, create=False):
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=SCOPES)
    book = gspread.authorize(creds).open_by_key(key)
    try:
        return book.worksheet('개선의견')
    except gspread.WorksheetNotFound:
        if not create:
            return None
        try:
            ws = book.add_worksheet(title='개선의견', rows=1000, cols=4)
        except gspread.exceptions.APIError:
            # 다른 사용자가 동시에 시트를 만든 경우 기존 시트를 다시 연다.
            return book.worksheet('개선의견')
        ws.append_row(FEEDBACK_HEADERS, value_input_option='RAW')
        return ws


def save_feedback(key, screen, author, message):
    message = message.strip()
    author = author.strip()
    if not message:
        raise ValueError('개선 의견을 입력해 주세요.')
    if len(message) > 2000 or len(author) > 50:
        raise ValueError('의견은 2,000자, 이름은 50자 이내로 입력해 주세요.')
    ws = feedback_worksheet(key, create=True)
    ws.append_row(
        [now_kst().strftime('%Y-%m-%d %H:%M:%S'), screen, author, message],
        value_input_option='RAW',
    )


def feedback_ui(key):
    if st.session_state.pop('feedback_saved', False):
        st.success('요청이 저장되었습니다. 감사합니다! (자동 알림이나 실시간 답변은 제공되지 않습니다.)')
    with st.expander('💬 감독 중 오류 신고 · 개선 요청', expanded=False):
        st.caption('체크인했는데 표시되지 않나요? 인원 현황에 필요한 정보가 있나요? 감독 중 발견한 오류와 개선 요청을 이곳에 남겨 주세요.')
        if st.session_state.pop('feedback_clear', False):
            st.session_state['feedback_message'] = ''
        with st.form('feedback_form'):
            report_date = st.date_input('날짜', value=now_kst().date(), key='feedback_date')
            message = st.text_area('사유 / 요청 내용',
                placeholder='예: 오늘 4층에서 체크인했는데 좌석판에 표시되지 않습니다. / 층별 인원을 더 크게 보고 싶습니다.',
                max_chars=1900, key='feedback_message')
            st.caption('필요한 경우 층·교시·학번·좌석을 내용에 함께 적어 주세요.')
            submitted = st.form_submit_button('요청 등록')
        if submitted:
            try:
                if not message.strip():
                    raise ValueError('사유 / 요청 내용을 입력해 주세요.')
                save_feedback(key, '전체 / 기타', '', f"[발생 날짜 {report_date:%Y/%m/%d}]" + chr(10) + message)
            except ValueError as exc:
                st.warning(str(exc))
            except Exception:
                st.error('의견을 저장하지 못했습니다. 입력 내용은 유지됩니다. 잠시 후 다시 등록해 주세요.')
            else:
                st.session_state['feedback_saved'] = True
                st.session_state['feedback_clear'] = True
                st.rerun()

    with st.expander('🔒 관리자용 오류·개선 요청 목록', expanded=False):
        configured_pin = str(st.secrets.get('supervisor_pin', '')).strip()
        if not configured_pin:
            st.info('감독교사 PIN이 설정되어야 의견 목록을 볼 수 있습니다.')
            return
        entered = st.text_input('감독교사 PIN', type='password', key='feedback_admin_pin')
        if entered != configured_pin:
            st.caption('감독교사 PIN을 입력하면 등록된 의견을 확인할 수 있습니다.')
            return
        # 인증 전에 의견을 조회하거나 브라우저에 전송하지 않는다.
        if st.button('의견 목록 불러오기 / 새로고침', key='feedback_load'):
            try:
                ws = feedback_worksheet(key)
                values = ws.get_all_values() if ws is not None else []
                rows = values[1:] if values and values[0] == FEEDBACK_HEADERS else values
                rows = [row[:4] + [''] * max(0, 4 - len(row)) for row in rows if any(row)]
                if not rows:
                    st.info('아직 등록된 의견이 없습니다.')
                else:
                    feedback = pd.DataFrame(rows, columns=FEEDBACK_HEADERS)
                    st.caption(f'총 {len(feedback)}건 · 최근 등록순')
                    st.dataframe(feedback.sort_values('등록일시', ascending=False),
                                 use_container_width=True, hide_index=True)
            except Exception:
                st.error('의견 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.')


# ── 고정값 ────────────────────────────────────────────
sheet_key = "1LH_AI8jvW-vNn9I8wsj8lIot16vuLzqyjbZfDqcNgM8"
ws_name   = "출석기록"
today     = now_kst().date()
board_only = st.query_params.get('board') == '1'
menu_options = ['🪑 감독 좌석판', '🏠 오늘 현황', '🏆 TOP6 시상', '📈 주차별 추이',
                '🏫 학년·반별', '🌍 어학과별', '👩‍🏫 담임용 조회', '📊 전년 비교']
if 'dashboard_menu' not in st.session_state:
    st.session_state['dashboard_menu'] = menu_options[0]
active_menu = menu_options[0] if board_only else st.session_state['dashboard_menu']
needs_history = active_menu != menu_options[0]

# ── 데이터 로드 ───────────────────────────────────────
with st.spinner("데이터 불러오는 중..."):
    df_all      = pd.DataFrame() if not needs_history else load_data(sheet_key, ws_name)
    df_students = load_student_list(sheet_key) if active_menu == menu_options[6] else pd.DataFrame()
    df_applications = load_optional_sheet(sheet_key, '야자신청') if not needs_history else pd.DataFrame()
    df_seats = load_optional_sheet(sheet_key, '좌석설정') if active_menu in (menu_options[0], menu_options[3]) else pd.DataFrame()

if df_all.empty and needs_history:
    st.markdown("""<div style='text-align:center;padding:60px 20px;color:#6b7280'>
        <div style='font-size:40px;margin-bottom:12px'>📭</div>
        <h3>데이터가 없습니다</h3></div>""", unsafe_allow_html=True)
    feedback_ui(sheet_key)
    st.stop()

df_valid = filter_valid(df_all)

# ── 대시보드 헤더 ─────────────────────────────────────
st.markdown(f"""
<div style='display:flex;align-items:center;gap:12px;margin-bottom:4px'>
  <span style='font-size:2rem'>🏫</span>
  <div>
    <h1 style='margin:0;font-size:1.7rem;color:#1d3a6e'>야간자율학습 출석 대시보드</h1>
    <p style='margin:0;color:#6b7280;font-size:0.82rem'>한영외국어고등학교 &nbsp;·&nbsp; {'실시간 감독 전용 화면' if board_only else ('실시간 감독 좌석판' if not needs_history else f'전체 {len(df_valid)}건')}</p>
  </div>
</div>""", unsafe_allow_html=True)

feedback_ui(sheet_key)

if not board_only:
    # A keyed radio preserves the existing menu labels but evaluates one page only.
    st.radio('메뉴', menu_options, horizontal=True, label_visibility='collapsed', key='dashboard_menu')


# ══════════════════════════════════════════════════
# 감독 좌석판: 신청 요일 + 지정석 + 실제 QR 좌석 비교
# ══════════════════════════════════════════════════
def render_seat_board():
    today = now_kst().date()
    st.markdown("<div class='section-title'>🪑 실시간 야자 감독 좌석판</div>", unsafe_allow_html=True)
    st.caption('iPad 좌석판 v12 · 출석기록 + 대기 로그 · 15초마다 확인')
    if not board_only:
        setup_data_ui(sheet_key)

    if df_applications.empty or df_seats.empty:
        empty_state("좌석판 초기 데이터가 없습니다. 감독교사 PIN으로 참여조사와 좌석배치표를 한 번 등록해 주세요.")
    else:
        try:
            initial_day = min(today, datetime.strptime(st.query_params.get('day', str(today)), '%Y-%m-%d').date())
        except ValueError:
            initial_day = today
        seat_day = st.date_input('조회 날짜', value=initial_day, max_value=today,
                                 format='YYYY/MM/DD', key='seat_board_day')
        period_options = ['1교시','3교시']
        if 'seat_board_period' not in st.session_state:
            requested_period = st.query_params.get('period')
            st.session_state['seat_board_period'] = requested_period if requested_period in period_options else ('3교시' if now_kst().hour >= 18 else '1교시')
        c_period, c_floor, c_room, c_refresh = st.columns([1,1.4,1.5,.5])
        with c_period:
            seat_period = st.selectbox('교시', period_options, key='seat_board_period')
        with c_floor:
            floors = df_seats['층'].dropna().astype(str).unique().tolist()
            seat_floor = st.selectbox('자습실', floors, index=floors.index(st.query_params['floor']) if st.query_params.get('floor') in floors else 0, key='seat_board_floor')
        floor_df = df_seats[df_seats['층'].astype(str) == seat_floor].copy()
        with c_room:
            rooms = floor_df['공간'].dropna().astype(str).unique().tolist()
            room_options = ['전체'] + rooms
            room_choice = st.selectbox('구역', room_options, index=room_options.index(st.query_params['room']) if st.query_params.get('room') in room_options else 0, key='seat_board_room')
        board_df = floor_df if room_choice == '전체' else floor_df[floor_df['공간'].astype(str) == room_choice]
        board_df = board_df.copy()
        with c_refresh:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button('🔄', help='새로고침', key='seat_board_refresh'):
                load_live_attendance.clear()
                live_day_start.clear()
                if seat_day != today:
                    load_data.clear()
                st.rerun()

        snapshot_key = f'live_snapshot_{seat_day}'
        try:
            live_data = load_live_attendance(sheet_key, seat_day) if seat_day == today else load_data(sheet_key, ws_name)
            if 'loaded_at' not in live_data.attrs:
                raise RuntimeError('source unavailable')
            st.session_state[snapshot_key] = live_data
        except Exception:
            live_data = st.session_state.get(snapshot_key)
            st.warning('출석 갱신이 지연되고 있습니다. 마지막 확인 화면을 유지하며 다시 시도합니다.')
            if live_data is None:
                st.info('출석 원본에 연결할 수 없습니다. 새로고침으로 다시 확인해 주세요.')
                return
        df_valid = filter_valid(live_data)
        st.session_state['board_seen'] = board_signature(live_data, seat_day, seat_period)
        st.session_state['board_config_seen'] = (frame_signature(df_applications), frame_signature(df_seats))

        day_name = '월화수목금토일'[seat_day.weekday()]
        apps = df_applications.copy()
        apps['학번키'] = apps['학번'].apply(lambda x: str(safe_int(x)) if safe_int(x) else '')
        apps_by_id = apps.set_index('학번키').to_dict('index')
        expected_ids = set(apps.loc[pd.to_numeric(apps[day_name], errors='coerce').fillna(0) > 0, '학번키']) \
                       if day_name in apps.columns else set()
        # 선택한 자습실의 학년만 오늘 대상에 포함한다.
        if '학년' in apps.columns:
            app_grades = pd.to_numeric(apps['학년'], errors='coerce')
            allowed_grades = [1] if '2층' in seat_floor else [2, 3]
            floor_student_ids = set(apps.loc[app_grades.isin(allowed_grades), '학번키'])
            expected_ids &= floor_student_ids

        checkins = df_valid.copy()
        checkins = checkins[checkins['날짜'] == pd.Timestamp(seat_day)] if '날짜' in checkins.columns else checkins.iloc[0:0]
        if '교시' in checkins.columns:
            checkins = checkins[checkins['교시'].astype(str) == seat_period]
        checkins['학번키'] = checkins.apply(normalize_student_id, axis=1) if not checkins.empty else pd.Series(dtype=str)
        seat_col = find_seat_column(checkins.columns)
        seat_source = checkins[seat_col] if seat_col else pd.Series('', index=checkins.index)
        if seat_col:
            checkins['좌석'] = seat_source
        checkins['좌석키'] = seat_source.apply(normalize_seat)
        manual_mask = checkins.get('출석구분', pd.Series('', index=checkins.index)).eq('수기 출석')
        manual_count = checkins.loc[manual_mask, '학번키'].nunique()
        if manual_count:
            st.caption(f'수기 출석 {manual_count}명 · 좌석 정보 없음')
        checkins = checkins.loc[~manual_mask]
        checked_by_id = {r['학번키']:r for _,r in checkins.iterrows() if r['학번키']}
        checked_by_seat = {r['좌석키']:r for _,r in checkins.iterrows() if r['좌석키']}

        fixed = df_seats[df_seats['좌석유형'].astype(str) == '지정석'].copy()
        assigned_by_id = {str(safe_int(r['지정학번'])):normalize_seat(r['좌석'])
                          for _,r in fixed.iterrows() if safe_int(r['지정학번'])}
        scoped_fixed = board_df[board_df['좌석유형'].astype(str) == '지정석'].copy()
        scoped_assigned_by_id = {str(safe_int(r['지정학번'])):normalize_seat(r['좌석'])
                                 for _,r in scoped_fixed.iterrows() if safe_int(r['지정학번'])}
        mismatched_ids = {sid for sid,r in checked_by_id.items()
                          if sid in assigned_by_id and normalize_seat(r.get('좌석')) != assigned_by_id[sid]}
        expected_fixed = expected_ids.intersection(scoped_assigned_by_id)
        scoped_mismatched_ids = {sid for sid in expected_fixed if sid in checked_by_id and
                                 normalize_seat(checked_by_id[sid].get('좌석')) != scoped_assigned_by_id[sid]}
        normal_count = sum(sid in checked_by_id and sid not in scoped_mismatched_ids for sid in expected_fixed)
        missing_count = sum(sid not in checked_by_id for sid in expected_fixed)

        # 지정석 신청 여부와 관계없이 실제 체크인 좌석이 이 층인 학생을 센다.
        floor_seat_keys = set(floor_df['좌석'].apply(normalize_seat)) - {''}
        board_seat_keys = set(board_df['좌석'].apply(normalize_seat)) - {''}
        floor_present_ids = {
            sid for sid, record in checked_by_id.items()
            if record['좌석키'] in floor_seat_keys
        }
        board_present_ids = {
            sid for sid, record in checked_by_id.items()
            if record['좌석키'] in board_seat_keys
        }
        present_columns = st.columns(2) if room_choice != '전체' else st.columns(1)
        present_columns[0].metric(f'{seat_floor} 체크인 전체 인원', f'{len(floor_present_ids)}명')
        if room_choice != '전체':
            present_columns[1].metric(f'{room_choice} 체크인 인원', f'{len(board_present_ids)}명')
        st.caption(
            f'{seat_day:%Y/%m/%d} · {seat_period} · 선택한 층의 실제 체크인 좌석 기준입니다. '
            '자유석·지정석 불일치 학생도 포함하고, 같은 학생의 중복 체크인은 1명으로 셉니다. '
            '퇴실 여부는 확인되지 않으므로 현재 재실 인원과 다를 수 있습니다.'
        )

        latest_time = '-'
        if not checkins.empty and '시간' in checkins.columns:
            # ISO time strings sort chronologically after zero-padding.
            parsed_times = pd.to_datetime(checkins['시간'].astype(str), format='%H:%M:%S', errors='coerce')
            if parsed_times.notna().any():
                latest_time = parsed_times.max().strftime('%H:%M:%S')
        st.caption(
            f"선택 날짜·교시 최근 체크인: {latest_time} · 자동 확인 15초"
        )

        m1,m2,m3,m4 = st.columns(4)
        m1.metric('오늘 지정석 대상', f'{len(expected_fixed)}명')
        m2.metric('지정석 정상 체크인', f'{normal_count}명')
        m3.metric('지정석 대상 중 미체크인', f'{missing_count}명')
        m4.metric('지정석 불일치', f'{len(scoped_mismatched_ids)}명')

        st.markdown("""<div class='legend'>
          <span><i class='legend-dot' style='background:#dcfce7;border:2px solid #22c55e'></i>정상 체크인</span>
          <span><i class='legend-dot' style='background:#fee2e2;border:2px solid #ef4444'></i>지정석 비어 있음</span>
          <span><i class='legend-dot' style='background:#ffedd5;border:2px solid #f97316'></i>다른 학생이 체크인</span>
          <span><i class='legend-dot' style='background:#f1f5f9;border:1px solid #cbd5e1'></i>오늘 미신청</span>
          <span><i class='legend-dot' style='background:white;border:3px solid #ef4444'></i>자유석</span>
          <span><i class='legend-dot' style='background:repeating-linear-gradient(135deg,#e2e8f0,#e2e8f0 4px,#fff 4px,#fff 8px);border:1px solid #94a3b8'></i>사용 불가</span>
        </div>""", unsafe_allow_html=True)

        board_df['행'] = pd.to_numeric(board_df['행'], errors='coerce')
        board_df['열'] = pd.to_numeric(board_df['열'], errors='coerce')
        board_df = board_df.dropna(subset=['행','열'])
        if board_df.empty:
            empty_state('표시할 좌석이 없습니다.')
        else:
            # 엑셀의 빈 행 높이를 그대로 늘이지 않고, 실제 좌석 행만 촘촘하게 재배치한다.
            unique_rows = sorted(int(v) for v in board_df['행'].unique())
            row_y, current_y, previous_row = {}, 14, None
            for excel_row in unique_rows:
                if previous_row is not None:
                    gap = excel_row - previous_row
                    current_y += 32 if gap == 1 else (42 if gap <= 3 else 54)
                row_y[excel_row] = current_y
                previous_row = excel_row
            min_col = int(board_df['열'].min())
            max_col = int(board_df['열'].max())
            board_width = (max_col - min_col + 1) * 27 + 70
            board_height = max(row_y.values()) + 55

            def map_excel_y(excel_row):
                """좌석이 없는 행에 있는 시설물도 압축된 좌석판 높이에 맞춰 배치한다."""
                if excel_row in row_y:
                    return row_y[excel_row]
                lower = [r for r in unique_rows if r < excel_row]
                upper = [r for r in unique_rows if r > excel_row]
                if lower and upper:
                    lo, hi = max(lower), min(upper)
                    ratio = (excel_row - lo) / (hi - lo)
                    return round(row_y[lo] + (row_y[hi] - row_y[lo]) * ratio)
                if lower:
                    lo = max(lower)
                    return row_y[lo] + min(54, (excel_row - lo) * 12)
                hi = min(upper)
                return max(8, row_y[hi] - min(54, (hi - excel_row) * 12))

            seat_items = []
            for _, seat_row in board_df.iterrows():
                seat = normalize_seat(seat_row['좌석'])
                seat_type = str(seat_row['좌석유형'])
                sid = str(safe_int(seat_row.get('지정학번'))) if safe_int(seat_row.get('지정학번')) else ''
                actual = checked_by_seat.get(seat)
                actual_sid = normalize_student_id(actual) if actual is not None else ''
                status, status_label = 'neutral', '오늘 미신청'
                display_sid = sid
                if seat_type == '사용불가':
                    if actual is not None:
                        status, status_label, display_sid = 'mismatch', '사용 불가석 체크인', actual_sid
                    else:
                        status, status_label, display_sid = 'unavailable', '사용 불가', ''
                elif seat_type == '자유석':
                    if actual is not None:
                        status = 'free-mismatch' if actual_sid in mismatched_ids else 'free-checked'
                        status_label, display_sid = ('지정석 불일치' if actual_sid in mismatched_ids else '자유석 체크인'), actual_sid
                    else:
                        status, status_label, display_sid = 'free', '비어 있는 자유석', ''
                elif actual is not None:
                    if actual_sid == sid:
                        status, status_label = 'checked', '정상 체크인'
                    else:
                        owner_actual = normalize_seat(checked_by_id.get(sid, {}).get('좌석'))
                        occupant_assigned = assigned_by_id.get(actual_sid, '')
                        is_swap = bool(owner_actual and occupant_assigned and owner_actual == occupant_assigned)
                        status, status_label = 'mismatch', ('상호 자리 교환' if is_swap else '다른 학생이 체크인')
                    display_sid = actual_sid
                elif sid in mismatched_ids:
                    status = 'missing'
                    status_label = f"지정석 비어 있음 · {normalize_seat(checked_by_id[sid].get('좌석'))}에서 체크인"
                elif sid in expected_ids:
                    status, status_label = 'missing', '오늘 신청 · 미체크인'
                info = apps_by_id.get(display_sid, {})
                days = ' · '.join(d for d in '월화수목금' if safe_int(info.get(d)) == 1)
                # 지정석이 비어 있어도 그 학생이 다른 좌석에서 체크인했다면
                # 학번 기준 기록에서 실제 좌석과 시각을 가져온다.
                student_checkin = actual if actual is not None else checked_by_id.get(display_sid)
                checkin_time = str(student_checkin.get('시간','')) if student_checkin is not None else ''
                owner_info = apps_by_id.get(sid, {})
                occupant_info = apps_by_id.get(actual_sid, {})
                owner_days = ' · '.join(d for d in '월화수목금' if safe_int(owner_info.get(d)) == 1)
                occupant_days = ' · '.join(d for d in '월화수목금' if safe_int(occupant_info.get(d)) == 1)
                seat_items.append({
                    'seat':seat, 'studentId':display_sid, 'name':str(info.get('성명','')),
                    'grade':str(info.get('학년','')), 'classNo':str(info.get('반','')), 'number':str(info.get('번호','')),
                    'days':days, 'assignedSeat':assigned_by_id.get(display_sid, '자유석' if seat_type == '자유석' else seat),
                    'actualSeat':normalize_seat(student_checkin.get('좌석')) if student_checkin is not None else '',
                    'checkinTime':checkin_time, 'status':status, 'statusLabel':status_label,
                    'ownerId':sid, 'ownerName':str(owner_info.get('성명','')), 'ownerGrade':str(owner_info.get('학년','')),
                    'ownerClass':str(owner_info.get('반','')), 'ownerNumber':str(owner_info.get('번호','')), 'ownerDays':owner_days,
                    'ownerActualSeat':normalize_seat(checked_by_id.get(sid, {}).get('좌석')),
                    'occupantId':actual_sid, 'occupantName':str(occupant_info.get('성명','')), 'occupantGrade':str(occupant_info.get('학년','')),
                    'occupantClass':str(occupant_info.get('반','')), 'occupantNumber':str(occupant_info.get('번호','')),
                    'occupantDays':occupant_days, 'occupantAssignedSeat':assigned_by_id.get(actual_sid, '자유석' if actual_sid else ''),
                    'seatType':seat_type, 'x':(int(seat_row['열']) - min_col) * 27 + 12,
                    'y':row_y[int(seat_row['행'])]
                })

            # 전체 보기에서는 엑셀의 큰 여백을 그대로 두지 않고 패드의 가로 화면에 맞게
            # 각 자습실의 위쪽을 맞춘 뒤 시설 통로를 사이에 둔다.
            facility_x_override = None
            if room_choice == '전체' and '2층' in seat_floor:
                left_seats = [s for s in seat_items if s['seat'].startswith('C-')]
                right_seats = [s for s in seat_items if s['seat'].split('-')[0] in {'A','B'}]
                if left_seats and right_seats:
                    left_x0, left_y0 = min(s['x'] for s in left_seats), min(s['y'] for s in left_seats)
                    right_x0, right_y0 = min(s['x'] for s in right_seats), min(s['y'] for s in right_seats)
                    left_width = max(s['x'] + 54 for s in left_seats) - left_x0
                    corridor_width = 176
                    for s in left_seats:
                        s['x'] = s['x'] - left_x0 + 30
                        s['y'] = s['y'] - left_y0 + 30
                    for s in right_seats:
                        s['x'] = s['x'] - right_x0 + 30 + left_width + corridor_width
                        s['y'] = s['y'] - right_y0 + 30
                    facility_x_override = 30 + left_width + 36

            # 4층 내실(E)도 외실(G·H) 왼쪽에 나란히 놓아 상단 공백을 없앤다.
            outer_shift_x = 0
            if room_choice == '전체' and '4층' in seat_floor:
                inner_seats = [s for s in seat_items if s['seat'].startswith('E-')]
                outer_seats = [s for s in seat_items if s['seat'].split('-')[0] in {'G','H'}]
                if inner_seats and outer_seats:
                    inner_left = min(s['x'] for s in inner_seats)
                    inner_top = min(s['y'] for s in inner_seats)
                    inner_right = max(s['x'] + 54 for s in inner_seats)
                    outer_left = min(s['x'] for s in outer_seats)
                    outer_top = min(s['y'] for s in outer_seats)
                    inner_width = inner_right - inner_left
                    outer_shift_x = inner_width + 58
                    for s in inner_seats:
                        s['x'] = s['x'] - inner_left + 30
                        s['y'] = s['y'] - inner_top + outer_top
                    for s in outer_seats:
                        s['x'] = s['x'] - outer_left + 30 + outer_shift_x

            def seat_bounds(prefixes, padding=12):
                selected = [s for s in seat_items if s['seat'].split('-')[0] in prefixes]
                if not selected:
                    return None
                left = min(s['x'] for s in selected) - padding
                top = min(s['y'] for s in selected) - padding
                right = max(s['x'] + 54 for s in selected) + padding
                bottom = max(s['y'] + 30 for s in selected) + padding
                return {'x':left, 'y':top, 'w':right-left, 'h':bottom-top}

            # 원본 좌석배치표에 표시된 공간과 시설물을 같은 위치 관계로 복원한다.
            map_items = []
            if room_choice == '전체' and '2층' in seat_floor:
                left_zone, right_zone = seat_bounds({'C'}, 18), seat_bounds({'A','B'}, 18)
                if left_zone:
                    map_items.append({**left_zone, 'kind':'zone zone-left', 'label':'좌측 자습실', 'sub':'94석'})
                if right_zone:
                    map_items.append({**right_zone, 'kind':'zone zone-right', 'label':'우측 자습실', 'sub':'143석'})
                facility_x = facility_x_override if facility_x_override is not None else (23 - min_col) * 27 + 12
                map_items.extend([
                    {'x':facility_x, 'y':map_excel_y(10), 'w':54, 'h':max(72, map_excel_y(18)-map_excel_y(10)+30),
                     'kind':'facility vertical', 'label':'화장실', 'sub':''},
                    {'x':facility_x, 'y':map_excel_y(22), 'w':108, 'h':max(92, map_excel_y(29)-map_excel_y(22)+30),
                     'kind':'facility', 'label':'충전', 'sub':'스테이션'},
                    {'x':facility_x, 'y':map_excel_y(34), 'w':54, 'h':max(72, map_excel_y(38)-map_excel_y(34)+30),
                     'kind':'facility vertical', 'label':'감독실', 'sub':''},
                ])
                board_height = max(board_height, *(i['y'] + i['h'] + 30 for i in map_items))
            elif room_choice == '전체' and '4층' in seat_floor:
                inner_zone, outer_zone = seat_bounds({'E'}, 18), seat_bounds({'G','H'}, 18)
                if inner_zone:
                    map_items.append({**inner_zone, 'kind':'zone zone-inner', 'label':'내실', 'sub':'40석'})
                if outer_zone:
                    map_items.append({**outer_zone, 'kind':'zone zone-outer', 'label':'외실', 'sub':'270석'})
                supervisor_x = (36 - min_col) * 27 + 12 - outer_left + 30 + outer_shift_x
                map_items.append({'x':supervisor_x, 'y':map_excel_y(24), 'w':108, 'h':58,
                                  'kind':'facility supervisor', 'label':'감독석', 'sub':''})
                board_width = max(board_width, supervisor_x + 132)
                board_height = max(board_height, *(i['y'] + i['h'] + 30 for i in map_items))

            # 실제 좌석·시설물의 최상단/최좌측을 기준으로 내부 여백까지 잘라낸다.
            # 원본 엑셀의 빈 행 좌표가 남아 좌석판 위가 비는 현상을 방지한다.
            content_left = min(
                min(s['x'] for s in seat_items),
                min((i['x'] for i in map_items), default=float('inf'))
            )
            content_top = min(
                min(s['y'] for s in seat_items),
                min((i['y'] for i in map_items), default=float('inf'))
            )
            shift_x, shift_y = content_left - 18, content_top - 18
            for item in seat_items:
                item['x'] -= shift_x
                item['y'] -= shift_y
            for item in map_items:
                item['x'] -= shift_x
                item['y'] -= shift_y

            # 실제 콘텐츠의 끝까지만 캔버스를 만들고 화면 안에 비율대로 맞춘다.
            content_right = max(
                max(s['x'] + 54 for s in seat_items),
                max((i['x'] + i['w'] for i in map_items), default=0)
            )
            content_bottom = max(
                max(s['y'] + 30 for s in seat_items),
                max((i['y'] + i['h'] for i in map_items), default=0)
            )
            board_width = max(360, content_right + 24)
            board_height = max(300, content_bottom + 36)

            payload = json.dumps(seat_items, ensure_ascii=False).replace('</', '<\\/')
            map_payload = json.dumps(map_items, ensure_ascii=False).replace('</', '<\\/')
            room_title = f'{seat_floor} · {room_choice}'
            room_title_json = json.dumps(room_title, ensure_ascii=False)
            from urllib.parse import urlencode
            live_url_json = json.dumps('https://hyfl-dashboard-iv8bnq2wpu22yxhkwcvpga.streamlit.app/?' + urlencode({'board':'1', 'floor':seat_floor, 'room':room_choice, 'day':str(seat_day), 'period':seat_period}))
            filter_key_json = json.dumps(f'seat-filter:{seat_day}:{seat_period}:{room_title}', ensure_ascii=False)
            component_html = f"""
            <!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1,minimum-scale=1,maximum-scale=5,user-scalable=yes'><style>
              *{{box-sizing:border-box}} body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;background:white;color:#1e293b}}
              .filters{{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px;font-size:12px}}
              .filters button{{border:1px solid #cbd5e1;border-radius:8px;padding:8px 10px;background:white;cursor:pointer}}
              .filters button[aria-pressed=true]{{background:#dbeafe;border-color:#2563eb;font-weight:700}}
              .seat.dimmed{{opacity:.12}}
              .wrap{{display:grid;grid-template-columns:minmax(0,1fr) 260px;gap:12px;height:655px;min-width:0}}
              .viewport{{position:relative;overflow:hidden;display:flex;align-items:flex-start;justify-content:center;min-width:0;min-height:0;padding:10px;background:#f8fafc;border:1px solid #dbe3ee;border-radius:14px;touch-action:pan-x pan-y pinch-zoom}}
              .stage{{position:relative;flex:none}}
              .canvas{{position:absolute;left:0;top:0;width:{board_width}px;height:{board_height}px;transform-origin:top left;background:#f8fafc}}
              .seat{{position:absolute;z-index:2;width:54px;height:30px;overflow:hidden;border-radius:6px;padding:2px;background:#f1f5f9;border:1px solid #cbd5e1;color:#64748b;cursor:pointer;text-align:center;line-height:1.05}}
              .seat b{{display:block;font-size:10px;white-space:nowrap}} .seat span{{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:8px;margin-top:2px}}
              .seat:hover,.seat.active{{outline:3px solid #2563eb;outline-offset:2px;z-index:3}}
              .checked{{background:#dcfce7;border:2px solid #22c55e;color:#166534}}
              .missing{{background:#fee2e2;border:2px solid #ef4444;color:#991b1b}}
              .mismatch{{background:#ffedd5;border:2px solid #f97316;color:#9a3412}}
              .free{{background:white;border:3px solid #ef4444;color:#991b1b}}
              .free-checked{{background:#dcfce7;border:3px solid #ef4444;box-shadow:inset 0 0 0 2px #22c55e;color:#166534}}
              .free-mismatch{{background:#ffedd5;border:3px solid #ef4444;box-shadow:inset 0 0 0 2px #f97316;color:#9a3412}}
              .unavailable{{background:repeating-linear-gradient(135deg,#e2e8f0,#e2e8f0 5px,#f8fafc 5px,#f8fafc 10px);border:1px solid #94a3b8;color:#94a3b8}}
              .map-item{{position:absolute;z-index:0;pointer-events:none;display:flex;align-items:center;justify-content:center;text-align:center}}
              .facility{{z-index:1;border:2px solid #64748b;border-radius:5px;background:rgba(255,255,255,.94);font-size:12px;font-weight:800;color:#334155;line-height:1.45;box-shadow:0 2px 5px rgba(15,23,42,.06)}}
              .facility.vertical{{writing-mode:vertical-rl;letter-spacing:4px}}
              .facility.supervisor{{border-color:#475569;background:#fff7ed;color:#9a3412}}
              .zone{{border:2px solid rgba(100,116,139,.35);border-radius:12px;background:rgba(255,255,255,.24)}}
              .zone::before{{content:attr(data-label);position:absolute;left:10px;top:-12px;border:1px solid #cbd5e1;border-radius:999px;background:white;padding:3px 9px;font-size:10px;font-weight:800;color:#475569;white-space:nowrap}}
              .zone::after{{content:attr(data-sub);position:absolute;left:50%;bottom:-25px;transform:translateX(-50%);font-size:12px;font-weight:800;color:#334155;white-space:nowrap}}
              .zone-left{{background:rgba(255,237,213,.18)}} .zone-right{{background:rgba(254,249,195,.18)}}
              .zone-inner{{background:rgba(243,232,255,.22);border-color:rgba(168,85,247,.35)}} .zone-outer{{background:rgba(219,234,254,.18);border-color:rgba(59,130,246,.3)}}
              .board-legend{{display:none;gap:14px;flex-wrap:wrap;align-items:center;padding:10px 14px;font-size:12px;color:#475569;background:white}}
              .board-legend span{{display:flex;align-items:center;white-space:nowrap}} .board-legend i{{width:14px;height:14px;border-radius:4px;display:inline-block;margin-right:5px}}
              .panel{{border:1px solid #dbe3ee;border-radius:14px;padding:18px;background:white;overflow:auto}}
              .open-board{{display:{'none' if board_only else 'block'};width:100%;margin:0 0 14px;padding:11px 12px;border:0;border-radius:10px;background:#1d4ed8;color:white;font-size:13px;font-weight:800;cursor:pointer}}
              .open-board:active{{background:#1e40af}}
              .panel h3{{font-size:16px;margin:0 0 4px;color:#1d3a6e}} .muted{{font-size:11px;color:#94a3b8;margin-bottom:16px}}
              .empty{{height:90%;display:flex;align-items:center;justify-content:center;text-align:center;color:#94a3b8;font-size:13px;line-height:1.6}}
              .badge{{display:inline-block;border-radius:999px;padding:5px 10px;font-size:11px;font-weight:700;margin:8px 0 15px;background:#f1f5f9}}
              .badge.checked{{background:#dcfce7;color:#166534;border:0}} .badge.missing{{background:#fee2e2;color:#991b1b;border:0}} .badge.mismatch,.badge.free-mismatch{{background:#ffedd5;color:#9a3412;border:0}}
              dl{{margin:0}} dt{{font-size:10px;color:#94a3b8;margin-top:12px}} dd{{margin:3px 0 0;font-size:13px;font-weight:650;color:#334155}}
              @media(max-width:900px){{
                .wrap{{grid-template-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr) 168px;gap:8px}}
                .panel{{padding:12px}} .empty{{height:100%}} dl{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:2px 10px}}
                dt{{margin-top:4px}} dd{{font-size:11px}}
              }}
              body.standalone .board-legend{{display:flex;height:42px}}
              body.standalone .wrap{{height:calc(100vh - 42px);padding:8px;background:white}}
              body.standalone .open-board{{display:none}}
            </style></head><body>
              <div class='board-legend'>
                <span><i style='background:#dcfce7;border:2px solid #22c55e'></i>정상 체크인</span>
                <span><i style='background:#fee2e2;border:2px solid #ef4444'></i>지정석 비어 있음</span>
                <span><i style='background:#ffedd5;border:2px solid #f97316'></i>다른 학생이 체크인</span>
                <span><i style='background:#f1f5f9;border:1px solid #cbd5e1'></i>오늘 미신청</span>
                <span><i style='background:white;border:3px solid #ef4444'></i>자유석</span>
                <span><i style='background:repeating-linear-gradient(135deg,#e2e8f0,#e2e8f0 4px,#fff 4px,#fff 8px);border:1px solid #94a3b8'></i>사용 불가</span>
              </div>
              <div class='filters' role='group' aria-label='좌석 색상 필터'>
                <button data-filter='all'>전체</button><button data-filter='missing'>🔴 지정석 비어 있음</button>
                <button data-filter='checked'>🟢 체크인</button><button data-filter='mismatch'>🟠 불일치</button>
                <span id='filterCount' aria-live='polite'></span>
              </div>
              <div class='wrap'>
                <div class='viewport' id='viewport'>
                  <div class='stage' id='stage'><div class='canvas' id='canvas'></div></div>
                </div>
                <aside class='panel'><button class='open-board' id='openBoard'>⛶ 전체 화면 좌석판 열기</button><div id='panel'><div class='empty'>좌석을 누르면<br>학생 정보가 표시됩니다.</div></div></aside>
              </div>
              <script>
                // 같은 출처로 허용되는 경우 Streamlit 상위 문서도 Safari 기본 확대를 허용한다.
                try {{
                  const parentViewport=window.parent.document.querySelector('meta[name="viewport"]');
                  if(parentViewport) parentViewport.setAttribute('content','width=device-width,initial-scale=1,minimum-scale=1,maximum-scale=5,user-scalable=yes');
                }} catch (_) {{}}
                const seats={payload}; const mapItems={map_payload}; const roomTitle={room_title_json};
                const naturalWidth={board_width}, naturalHeight={board_height};
                const viewport=document.getElementById('viewport'), stage=document.getElementById('stage');
                const canvas=document.getElementById('canvas'), panel=document.getElementById('panel');
                const safe=v=>String(v??'').replace(/[&<>\"']/g,m=>({{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}}[m]));
                const standalone=window.top===window.self;
                if(standalone){{document.body.classList.add('standalone');document.title='야자 감독 좌석판 · '+roomTitle;}}
                document.getElementById('openBoard').onclick=()=>window.open({live_url_json},'_blank','noopener');
                const storageKey={filter_key_json};
                let saved={{}};
                try{{saved=JSON.parse(localStorage.getItem(storageKey)||'{{}}');}}catch(_){{}}
                let activeFilter=['all','missing','checked','mismatch'].includes(saved.filter)?saved.filter:'all';
                let selectedSeat=saved.seat||'';
                const remember=()=>{{try{{localStorage.setItem(storageKey,JSON.stringify({{filter:activeFilter,seat:selectedSeat}}));}}catch(_){{}}}};
                const group=s=>s.status==='free-checked'?'checked':s.status==='free-mismatch'?'mismatch':s.status;
                function applyFilter(){{
                  let count=0;
                  document.querySelectorAll('.seat').forEach(el=>{{
                    const match=activeFilter==='all'||el.dataset.group===activeFilter;
                    el.classList.toggle('dimmed',!match); if(match) count++;
                  }});
                  document.querySelectorAll('[data-filter]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.filter===activeFilter)));
                  document.getElementById('filterCount').textContent=count+'석';
                  remember();
                }}
                document.querySelectorAll('[data-filter]').forEach(el=>el.onclick=()=>{{activeFilter=el.dataset.filter;applyFilter();}});
                function fitBoard(){{
                  const styles=getComputedStyle(viewport);
                  const usableW=viewport.clientWidth-parseFloat(styles.paddingLeft)-parseFloat(styles.paddingRight);
                  const usableH=viewport.clientHeight-parseFloat(styles.paddingTop)-parseFloat(styles.paddingBottom);
                  const scale=Math.min(usableW/naturalWidth,usableH/naturalHeight);
                  canvas.style.transform=`scale(${{scale}})`;
                  stage.style.width=(naturalWidth*scale)+'px'; stage.style.height=(naturalHeight*scale)+'px';
                }}
                mapItems.forEach(item=>{{
                  const el=document.createElement('div'); el.className='map-item '+item.kind;
                  el.style.left=item.x+'px'; el.style.top=item.y+'px'; el.style.width=item.w+'px'; el.style.height=item.h+'px';
                  el.dataset.label=item.label||''; el.dataset.sub=item.sub||'';
                  if(item.kind.includes('facility')) el.innerHTML='<div>'+safe(item.label)+(item.sub?'<br>'+safe(item.sub):'')+'</div>';
                  canvas.appendChild(el);
                }});
                seats.forEach(s=>{{
                  const el=document.createElement('button'); el.className='seat '+s.status; el.style.left=s.x+'px'; el.style.top=s.y+'px';
                  el.innerHTML='<b>'+safe(s.seat)+'</b><span>'+safe(s.studentId||s.statusLabel)+'</span>';
                  el.dataset.group=group(s);
                  el.onclick=()=>{{selectedSeat=s.seat;remember();document.querySelectorAll('.seat.active').forEach(x=>x.classList.remove('active'));el.classList.add('active');
                    const person=(id,grade,classNo,number,name,emptyLabel)=>name ? `${{safe(grade)}}학년 ${{safe(classNo)}}반 ${{safe(number)}}번 ${{safe(name)}} (${{safe(id)}})` : emptyLabel;
                    const owner=person(s.ownerId,s.ownerGrade,s.ownerClass,s.ownerNumber,s.ownerName,s.seatType==='자유석'?'자유석':'배정 학생 없음');
                    const occupant=person(s.occupantId,s.occupantGrade,s.occupantClass,s.occupantNumber,s.occupantName,'체크인 학생 없음');
                    panel.innerHTML=`<h3>${{safe(s.seat)}}</h3><div class='muted'>${{safe(roomTitle)}}</div><span class='badge ${{safe(s.status)}}'>${{safe(s.statusLabel)}}</span><dl>
                    <dt>좌석 주인</dt><dd>${{owner}}</dd><dt>좌석 주인 신청 요일</dt><dd>${{safe(s.ownerDays||'-')}}</dd><dt>좌석 주인 체크인 위치</dt><dd>${{safe(s.ownerActualSeat||'-')}}</dd>
                    <dt>실제 체크인 학생</dt><dd>${{occupant}}</dd><dt>실제 학생 신청 요일</dt><dd>${{safe(s.occupantDays||'-')}}</dd><dt>실제 학생 지정 좌석</dt><dd>${{safe(s.occupantAssignedSeat||'-')}}</dd>
                    <dt>체크인 좌석</dt><dd>${{safe(s.actualSeat||'-')}}</dd><dt>체크인 시각</dt><dd>${{safe(s.checkinTime||'-')}}</dd></dl>`;
                  }}; canvas.appendChild(el); if(s.seat===selectedSeat) el.click();
                }});
                applyFilter();
                new ResizeObserver(fitBoard).observe(viewport); fitBoard();
              </script></body></html>
            """
            components.html(component_html, height=715, scrolling=False)

@st.fragment(run_every=15)
def poll_seat_board():
    # Only this small status line reruns while the main board/iframe stays mounted.
    day = st.session_state.get('seat_board_day', now_kst().date())
    period = st.session_state.get('seat_board_period', '1교시')
    snapshot_key = f'live_snapshot_{day}'
    try:
        frame = load_live_attendance(sheet_key, day) if day == now_kst().date() else load_data(sheet_key, ws_name)
        if 'loaded_at' not in frame.attrs:
            raise RuntimeError('source unavailable')
        st.session_state[snapshot_key] = frame
        apps = load_optional_sheet(sheet_key, '야자신청')
        seats = load_optional_sheet(sheet_key, '좌석설정')
        if apps.empty or seats.empty:
            st.warning('신청 명단·좌석 설정을 확인할 수 없습니다. 기존 좌석판을 유지합니다.')
            return
        config_changed = (not apps.empty and not seats.empty and
            st.session_state.get('board_config_seen') != (frame_signature(apps), frame_signature(seats)))
        if st.session_state.get('board_seen') != board_signature(frame, day, period) or config_changed:
            # The next full run draws only the currently selected page.
            st.rerun()
        st.caption(f"출석 확인 정상 · 마지막 원본 조회: {frame.attrs['loaded_at']} (한국시간) · 15초마다 확인 · 대기 로그 {frame.attrs.get('pending_count', 0)}명 포함")
        unmatched = frame.attrs.get('unmatched_pending', 0)
        invalid = frame.attrs.get('invalid_pending', 0)
        if unmatched or invalid:
            st.warning(f'대기 로그 중 학생목록 미확인 {unmatched}건 · 형식 확인 필요 {invalid}건은 인원에 포함하지 않았습니다.')
    except Exception:
        previous = st.session_state.get(snapshot_key)
        last = previous.attrs.get('loaded_at', '-') if previous is not None else '-'
        st.warning(f'출석 갱신 지연 · 마지막 성공: {last} · 기존 좌석판을 유지하며 15초마다 다시 확인합니다.')

if active_menu == menu_options[0]:
    render_seat_board()
    poll_seat_board()

if board_only:
    st.stop()

# ══════════════════════════════════════════════════
# TAB 1: 오늘 현황
# ══════════════════════════════════════════════════
if active_menu == menu_options[1]:
    if "tab1_selected_day" not in st.session_state:
        st.session_state["tab1_selected_day"] = today

    col_title_t1, col_spacer, col_cal = st.columns([3, 3, 2])
    with col_title_t1:
        st.markdown("<div style='margin-top:8px;font-size:1.1rem;font-weight:700;color:#1d3a6e'>📊 출석 현황</div>",
                    unsafe_allow_html=True)
    with col_cal:
        picked = st.date_input("", value=st.session_state["tab1_selected_day"],
                               max_value=today, format="YYYY/MM/DD",
                               label_visibility="collapsed")
        if picked != st.session_state["tab1_selected_day"]:
            st.session_state["tab1_selected_day"] = picked
            st.rerun()

    selected_day = st.session_state["tab1_selected_day"]

    dow_map = {0:'월',1:'화',2:'수',3:'목',4:'금',5:'토',6:'일'}
    dow = dow_map[selected_day.weekday()]
    is_today_flag = selected_day == today
    badge_text = f"📅 {selected_day.year}년 {selected_day.month}월 {selected_day.day}일 ({dow}){' · 오늘' if is_today_flag else ''}"

    col_badge, col_shortcuts = st.columns([3, 2])
    with col_badge:
        st.markdown(f"""<div style='margin-bottom:12px'>
          <span style='background:#eff6ff;border:1.5px solid #3b82f6;border-radius:20px;
            padding:4px 14px;font-size:12px;font-weight:600;color:#3b82f6'>{badge_text}</span>
        </div>""", unsafe_allow_html=True)
    with col_shortcuts:
        sc1, sc2 = st.columns(2)
        with sc1:
            if st.button("어제", use_container_width=True, key="tab1_yesterday"):
                st.session_state["tab1_selected_day"] = today - timedelta(days=1)
                st.rerun()
        with sc2:
            if st.button("오늘", use_container_width=True, key="tab1_today"):
                st.session_state["tab1_selected_day"] = today
                st.rerun()

    st.markdown("<hr style='border:none;border-top:2px solid #3b82f6;margin-bottom:16px'>", unsafe_allow_html=True)

    today_ts   = pd.Timestamp(selected_day)
    df_today   = df_all[df_all['날짜']==today_ts] if '날짜' in df_all.columns else pd.DataFrame()
    df_today_v = filter_valid(df_today)

    def cnt(df_t, grade=None, period=None):
        d = df_t.copy()
        if grade  and '학년' in d.columns: d = d[d['학년']==grade]
        if period and '교시' in d.columns: d = d[d['교시']==period]
        return d['이메일'].nunique() if '이메일' in d.columns and not d.empty else 0

    # ★ 교시 라벨 통일: '3교시'
    p1_label = '1교시'
    p2_label = '3교시'

    data_table = {
        '학년':   ['1학년','2학년','3학년','✅ 전체'],
        '1교시':  [cnt(df_today_v,1,p1_label),cnt(df_today_v,2,p1_label),
                   cnt(df_today_v,3,p1_label),cnt(df_today_v,None,p1_label)],
        '3교시':  [cnt(df_today_v,1,p2_label),cnt(df_today_v,2,p2_label),
                   cnt(df_today_v,3,p2_label),cnt(df_today_v,None,p2_label)],
        # 1교시와 3교시를 더하지 않고, 그날 한 번이라도 참여한 학생을 1명으로 센다.
        '합계':    [cnt(df_today_v,1),cnt(df_today_v,2),
                   cnt(df_today_v,3),cnt(df_today_v)],
    }

    tbody = ""
    for label,v1,v2,vt in zip(data_table['학년'],data_table['1교시'],data_table['3교시'],data_table['합계']):
        is_total = (label=='✅ 전체')
        bg = '#f0fdf4' if is_total else 'white'
        fw = '700'    if is_total else '500'
        fs = '1.2rem' if is_total else '1.4rem'
        tbody += f"<tr style='background:{bg}'><td style='padding:16px 24px;font-weight:{fw};font-size:1rem;border-bottom:1px solid #f3f4f6'>{label}</td><td style='padding:16px;text-align:center;font-weight:{fw};font-size:{fs};color:#3b82f6;border-bottom:1px solid #f3f4f6'>{v1}명</td><td style='padding:16px;text-align:center;font-weight:{fw};font-size:{fs};color:#8b5cf6;border-bottom:1px solid #f3f4f6'>{v2}명</td><td style='padding:16px;text-align:center;font-weight:{fw};font-size:{fs};color:#10b981;border-bottom:1px solid #f3f4f6'>{vt}명</td></tr>"

    # ★ 테이블 헤더도 '3교시'로 변경
    st.markdown(f"""<table style='width:100%;border-collapse:collapse;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(26,47,90,0.08);margin-bottom:20px'>
      <thead><tr style='background:#1d3a6e;color:white'>
        <th style='padding:16px 24px;text-align:left;font-size:0.95rem;width:22%'>학년</th>
        <th style='padding:16px;text-align:center;font-size:0.95rem;width:26%'>1교시<br><span style='font-size:0.75rem;opacity:0.8;font-weight:400'>16:10 ~ 17:40</span></th>
        <th style='padding:16px;text-align:center;font-size:0.95rem;width:26%'>3교시<br><span style='font-size:0.75rem;opacity:0.8;font-weight:400'>18:40 ~ 21:50</span></th>
        <th style='padding:16px;text-align:center;font-size:0.95rem;width:26%'>참여 인원<br><span style='font-size:0.75rem;opacity:0.8;font-weight:400'>중복 제외</span></th>
      </tr></thead><tbody>{tbody}</tbody></table>""", unsafe_allow_html=True)

    if df_today_v.empty:
        empty_state("선택한 날짜의 출석 데이터가 없습니다.")
    else:
        col_l, col_r = st.columns(2)
        with col_l:
            st.markdown("<div class='section-title'>학년별 참여 인원</div>", unsafe_allow_html=True)
            if '학년' in df_today_v.columns and '이메일' in df_today_v.columns:
                gd = df_today_v.groupby('학년')['이메일'].nunique().reset_index().rename(columns={'이메일':'학생수'})
                gd['학년명'] = gd['학년'].apply(lambda x: f"{int(x)}학년")
                fig = px.bar(gd, x='학년명', y='학생수', color='학생수',
                             color_continuous_scale=['#93c5fd','#1d4ed8'], text='학생수')
                fig.update_traces(textposition='outside')
                fig.update_layout(showlegend=False, coloraxis_showscale=False,
                                  plot_bgcolor='white', paper_bgcolor='white',
                                  margin=dict(t=20,b=0), height=260)
                st.plotly_chart(fig, use_container_width=True)
        with col_r:
            st.markdown("<div class='section-title'>반별 참여 인원</div>", unsafe_allow_html=True)
            if '학년' in df_today_v.columns and '반' in df_today_v.columns:
                cd = df_today_v.groupby(['학년','반'])['이메일'].nunique().reset_index().rename(columns={'이메일':'학생수'})
                cd['반명'] = cd.apply(lambda r: make_label(r['학년'],r['반']), axis=1)
                cd = cd[cd['반명']!='미확인']
                if not cd.empty:
                    fig2 = px.bar(cd, x='반명', y='학생수', color='학년',
                                  text='학생수', color_continuous_scale='Blues')
                    fig2.update_traces(textposition='outside')
                    fig2.update_layout(plot_bgcolor='white', paper_bgcolor='white',
                                       margin=dict(t=20,b=0), height=260,
                                       showlegend=False, coloraxis_showscale=False)
                    st.plotly_chart(fig2, use_container_width=True)
                else:
                    empty_state("반별 데이터 없음")

        st.markdown("<div class='section-title'>출석 명단</div>", unsafe_allow_html=True)
        show_cols = [c for c in ['학년','반','번호','이름','교시','좌석','시간'] if c in df_today_v.columns]
        if show_cols:
            sort_by = [c for c in ['학년','반','번호'] if c in show_cols]
            st.dataframe(df_today_v[show_cols].sort_values(sort_by) if sort_by else df_today_v[show_cols],
                         use_container_width=True, height=320)

# ══════════════════════════════════════════════════
# 전년 비교: 숨김 시트 출석기록_2025와 현재 출석기록 비교
# ══════════════════════════════════════════════════
if active_menu == menu_options[7]:
    st.markdown("<div class='section-title'>📊 2025년 · 2026년 기간별 참여 인원 비교</div>", unsafe_allow_html=True)
    st.caption("각 기간에 한 번이라도 체크인한 학생을 1명으로 계산합니다. 여러 날짜·교시에 참여해도 중복 집계하지 않습니다.")

    if 'historical_compare_loaded' not in st.session_state:
        st.session_state['historical_compare_loaded'] = False
    if not st.session_state['historical_compare_loaded']:
        if st.button('📥 작년 데이터 불러오기', type='primary', key='load_historical_compare'):
            st.session_state['historical_compare_loaded'] = True
            st.rerun()

    if st.session_state['historical_compare_loaded']:
        with st.spinner('2025년 출석 기록을 불러오는 중...'):
            df_previous_valid = filter_valid(load_historical_data(sheet_key))
    else:
        df_previous_valid = pd.DataFrame()

    if not st.session_state['historical_compare_loaded']:
        st.info("전년 비교가 필요할 때만 작년 데이터를 불러옵니다. 평소 대시보드 시작 속도에는 영향을 주지 않습니다.")
    elif df_previous_valid.empty:
        empty_state("출석기록_2025 시트를 불러오지 못했거나 작년 데이터가 없습니다.")
    else:
        old_min = df_previous_valid['날짜'].min().date()
        old_max = df_previous_valid['날짜'].max().date()
        new_min = df_valid['날짜'].min().date()
        new_max = df_valid['날짜'].max().date()

        this_week_start = today - timedelta(days=today.weekday())
        default_new_start = max(new_min, this_week_start)
        default_new_end = min(new_max, today)
        if default_new_start > default_new_end:
            default_new_start = default_new_end = new_max
        # 52주(364일)를 빼면 작년에도 같은 요일끼리 정확히 대응한다.
        default_old_start = default_new_start - timedelta(days=364)
        default_old_end = default_new_end - timedelta(days=364)
        default_old_start = min(max(default_old_start, old_min), old_max)
        default_old_end = min(max(default_old_end, old_min), old_max)
        if default_old_start > default_old_end:
            default_old_start = default_old_end = old_max

        c_old, c_new = st.columns(2)
        with c_old:
            st.markdown("**2025년 비교 기간**")
            old_c1, old_c2 = st.columns(2)
            with old_c1:
                old_start = st.date_input(
                    "시작일", value=default_old_start, min_value=old_min, max_value=old_max,
                    format="YYYY/MM/DD", key="compare_old_start_v2")
            with old_c2:
                old_end = st.date_input(
                    "종료일", value=default_old_end, min_value=old_min, max_value=old_max,
                    format="YYYY/MM/DD", key="compare_old_end_v2")
        with c_new:
            st.markdown("**2026년 비교 기간**")
            new_c1, new_c2 = st.columns(2)
            with new_c1:
                new_start = st.date_input(
                    "시작일", value=default_new_start, min_value=new_min, max_value=new_max,
                    format="YYYY/MM/DD", key="compare_new_start_v2")
            with new_c2:
                new_end = st.date_input(
                    "종료일", value=default_new_end, min_value=new_min, max_value=new_max,
                    format="YYYY/MM/DD", key="compare_new_end_v2")

        if old_start > old_end or new_start > new_end:
            st.warning("시작일은 종료일보다 늦을 수 없습니다.")
        else:
            old_period = add_participant_key(filter_period(df_previous_valid, old_start, old_end))
            new_period = add_participant_key(filter_period(df_valid, new_start, new_end))
            old_total = old_period['_참여자키'].nunique() if not old_period.empty else 0
            new_total = new_period['_참여자키'].nunique() if not new_period.empty else 0
            change = new_total - old_total
            rate = ((change / old_total) * 100) if old_total else None

            m1,m2,m3,m4 = st.columns(4)
            with m1: st.metric("2025년 참여", f"{old_total}명")
            with m2: st.metric("2026년 참여", f"{new_total}명")
            with m3: st.metric("증감", f"{change:+d}명")
            with m4: st.metric("증감률", f"{rate:+.1f}%" if rate is not None else "-")

            if old_period.empty or new_period.empty:
                st.warning("선택한 두 기간 중 한쪽에 출석 기록이 없습니다. 기간을 다시 확인해 주세요.")

            st.markdown("<div class='section-title'>날짜별·학년별 참여 인원</div>", unsafe_allow_html=True)
            st.caption("두 기간의 첫날부터 같은 순서의 날짜끼리 비교합니다. 기본 설정에서는 같은 요일끼리 대응합니다.")
            old_days = pd.date_range(old_start, old_end, freq='D')
            new_days = pd.date_range(new_start, new_end, freq='D')
            day_rows = []
            dow_names = ['월','화','수','목','금','토','일']

            def daily_grade_count(d, day, grade=None):
                if d.empty or '날짜' not in d.columns: return 0
                selected = d[d['날짜'] == pd.Timestamp(day)]
                if grade is not None and '학년' in selected.columns:
                    selected = selected[selected['학년'] == grade]
                return selected['_참여자키'].nunique() if not selected.empty else 0

            for idx in range(max(len(old_days), len(new_days))):
                old_day = old_days[idx] if idx < len(old_days) else None
                new_day = new_days[idx] if idx < len(new_days) else None
                old_all = daily_grade_count(old_period, old_day) if old_day is not None else 0
                new_all = daily_grade_count(new_period, new_day) if new_day is not None else 0
                display_day = new_day if new_day is not None else old_day
                day_rows.append({
                    '요일': dow_names[display_day.weekday()] if display_day is not None else '-',
                    '2025 날짜': old_day.strftime('%m/%d') if old_day is not None else '-',
                    '2025 1학년': daily_grade_count(old_period, old_day, 1) if old_day is not None else 0,
                    '2025 2학년': daily_grade_count(old_period, old_day, 2) if old_day is not None else 0,
                    '2025 3학년': daily_grade_count(old_period, old_day, 3) if old_day is not None else 0,
                    '2025 전체': old_all,
                    '2026 날짜': new_day.strftime('%m/%d') if new_day is not None else '-',
                    '2026 1학년': daily_grade_count(new_period, new_day, 1) if new_day is not None else 0,
                    '2026 2학년': daily_grade_count(new_period, new_day, 2) if new_day is not None else 0,
                    '2026 3학년': daily_grade_count(new_period, new_day, 3) if new_day is not None else 0,
                    '2026 전체': new_all,
                    '전체 증감': new_all - old_all,
                })
            st.dataframe(pd.DataFrame(day_rows), use_container_width=True, hide_index=True)

            grade_cmp = compare_counts(
                old_period, new_period, ['학년'],
                lambda r: f"{int(r['학년'])}학년" if pd.notna(r['학년']) else '미확인')
            if not grade_cmp.empty:
                st.markdown("<div class='section-title'>학년별 비교</div>", unsafe_allow_html=True)
                chart_df = grade_cmp.melt(id_vars=['구분'], value_vars=['2025년','2026년'],
                                          var_name='연도', value_name='참여 학생 수')
                fig = px.bar(chart_df, x='구분', y='참여 학생 수', color='연도', barmode='group',
                             text='참여 학생 수', color_discrete_map={'2025년':'#94a3b8','2026년':'#2d7ef7'})
                fig.update_traces(textposition='outside')
                fig.update_layout(plot_bgcolor='white', paper_bgcolor='white', height=330,
                                  margin=dict(t=20,b=20), legend_title_text='')
                st.plotly_chart(fig, use_container_width=True)
                st.dataframe(grade_cmp[['구분','2025년','2026년','증감']],
                             use_container_width=True, hide_index=True)

            class_cmp = compare_counts(
                old_period, new_period, ['학년','반'],
                lambda r: make_label(r['학년'], r['반']))
            dept_cmp = compare_counts(
                old_period, new_period, ['어학과'],
                lambda r: str(r['어학과']))

            left, right = st.columns(2)
            with left:
                st.markdown("<div class='section-title'>반별 비교</div>", unsafe_allow_html=True)
                if class_cmp.empty:
                    empty_state("반별 비교 데이터가 없습니다.")
                else:
                    class_cmp = class_cmp[class_cmp['구분']!='미확인'].sort_values(['학년','반'])
                    st.dataframe(class_cmp[['구분','2025년','2026년','증감']],
                                 use_container_width=True, hide_index=True, height=430)
            with right:
                st.markdown("<div class='section-title'>어학과별 비교</div>", unsafe_allow_html=True)
                if dept_cmp.empty:
                    empty_state("어학과별 비교 데이터가 없습니다.")
                else:
                    st.dataframe(dept_cmp[['구분','2025년','2026년','증감']].sort_values('구분'),
                                 use_container_width=True, hide_index=True, height=430)

            st.caption(f"선택 기간 · 2025년 {old_start}~{old_end} / 2026년 {new_start}~{new_end}")

# ══════════════════════════════════════════════════
# TAB 2: TOP6 시상
# ══════════════════════════════════════════════════
if active_menu == menu_options[2]:
    start_date, end_date = period_filter_ui("t2")
    df = filter_period(df_valid, start_date, end_date)
    st.markdown("<div class='section-title'>🏆 기간 내 TOP6 현황</div>", unsafe_allow_html=True)
    st.caption(f"기간: {start_date} ~ {end_date}")

    if df.empty or '이메일' not in df.columns:
        empty_state("선택 기간에 데이터가 없습니다.")
    else:
        grp_cols = [c for c in ['이메일','이름','학년','반'] if c in df.columns]

        # ★ TOP6는 하루에 1교시+3교시를 모두 출석한 날만 인정한다 (한 교시만 출석한 날은 카운트하지 않음)
        if '교시' in df.columns and '날짜' in df.columns:
            day_periods = df.groupby(grp_cols + ['날짜'])['교시'].apply(lambda s: set(s)).reset_index(name='교시집합')
            day_periods['완전출석'] = day_periods['교시집합'].apply(lambda s: {'1교시','3교시'}.issubset(s))
            full_days = day_periods[day_periods['완전출석']]
            stu = full_days.groupby(grp_cols).agg(체크인수=('날짜','nunique')).reset_index()
        else:
            stu = df.groupby(grp_cols).agg(체크인수=('날짜','nunique')).reset_index()

        def show_top3(data, title, score_col='체크인수'):
            st.markdown(f"**{title}**")
            if data.empty: empty_state("데이터 없음"); return
            sorted_data = data.sort_values(score_col, ascending=False).reset_index(drop=True)
            # ★ 6위와 동점인 학생도 모두 "공동 6위"로 함께 표시
            cutoff_val = sorted_data[score_col].iloc[min(5, len(sorted_data)-1)]
            top = sorted_data[sorted_data[score_col] >= cutoff_val].reset_index(drop=True)
            for i, row in top.iterrows():
                rank  = int((top[score_col] > row[score_col]).sum()) + 1
                medal = MEDALS[rank-1] if rank<=3 else f"{rank}위"
                cls   = ['gold','silver','bronze'][rank-1] if rank<=3 else ''
                name  = row.get('이름',''); grade=safe_int(row.get('학년','')); klass=safe_int(row.get('반',''))
                dept  = row['어학과'] if '어학과' in row.index else ''
                info  = f"{grade}학년 {klass}반 {dept}" if grade and klass else ''
                cnt_v = int(row[score_col])
                st.markdown(f"""<div class="top3-card {cls}">
                  <span style="font-size:1.3rem">{medal}</span>
                  <strong style="font-size:1rem;margin-left:8px">{name}</strong>
                  <span style="color:#6b7280;font-size:0.85rem;margin-left:8px">{info}</span>
                  <span style="float:right;color:#2d7ef7;font-weight:700">{cnt_v}일 (1·3교시 모두 출석)</span>
                </div>""", unsafe_allow_html=True)

        st.markdown("<div class='section-title'>🌟 전체 학생 TOP6</div>", unsafe_allow_html=True)
        if '어학과' not in stu.columns and '반' in df.columns:
            stu['어학과'] = stu['반'].apply(lambda k: (
                '중국어과' if k<=2 else '일본어과' if k<=4 else '독일어과'
                if k<=6 else '프랑스어과' if k<=8 else '스페인어과') if pd.notna(k) else '')
        show_top3(stu, "🏅 전체 TOP6")
        st.markdown("---")

        st.markdown("<div class='section-title'>📚 학년별 TOP6</div>", unsafe_allow_html=True)
        gc1,gc2,gc3 = st.columns(3)
        for col,grade_n in zip([gc1,gc2,gc3],[1,2,3]):
            with col:
                show_top3(stu[stu['학년']==grade_n] if '학년' in stu.columns else pd.DataFrame(),
                          f"🎓 {grade_n}학년 TOP6")
        st.markdown("---")

        st.markdown("<div class='section-title'>🏫 반별 TOP6</div>", unsafe_allow_html=True)
        if '학년' in df.columns and '반' in df.columns and '이메일' in df.columns:
            if '교시' in df.columns and '날짜' in df.columns:
                cls_day_periods = df.groupby(['학년','반','이메일','날짜'])['교시'].apply(lambda s: set(s)).reset_index(name='교시집합')
                cls_day_periods['완전출석'] = cls_day_periods['교시집합'].apply(lambda s: {'1교시','3교시'}.issubset(s))
                cls_full_days = cls_day_periods[cls_day_periods['완전출석']]
                cls_sum = cls_full_days.groupby(['학년','반']).agg(체크인수=('날짜','count'),고유학생수=('이메일','nunique')).reset_index()
            else:
                cls_sum = df.groupby(['학년','반']).agg(체크인수=('이메일','count'),고유학생수=('이메일','nunique')).reset_index()
            cls_sum['반명'] = cls_sum.apply(lambda r: make_label(r['학년'],r['반']),axis=1)
            cls_valid = cls_sum[cls_sum['반명']!='미확인'].sort_values('체크인수', ascending=False).reset_index(drop=True)
            if cls_valid.empty:
                cls_top = cls_valid
            else:
                # ★ 6위와 동점인 반도 모두 "공동 6위"로 함께 표시
                cls_cutoff = cls_valid['체크인수'].iloc[min(5, len(cls_valid)-1)]
                cls_top = cls_valid[cls_valid['체크인수'] >= cls_cutoff].reset_index(drop=True)
            for chunk_start in range(0, len(cls_top), 3):
                chunk = cls_top.iloc[chunk_start:chunk_start+3]
                cols = st.columns(3)
                for col,(i,row) in zip(cols,chunk.iterrows()):
                    with col:
                        rank  = int((cls_top['체크인수'] > row['체크인수']).sum()) + 1
                        medal = MEDALS[rank-1] if rank<=3 else f"{rank}위"
                        cls   = ['gold','silver','bronze'][rank-1] if rank<=3 else ''
                        st.markdown(f"""<div class="top3-card {cls}">
                          <div style="font-size:1.5rem;text-align:center">{medal}</div>
                          <div style="text-align:center;font-size:1.1rem;font-weight:700">{row['반명']}</div>
                          <div style="text-align:center;color:#2d7ef7">완전출석 {int(row['체크인수'])}일</div>
                          <div style="text-align:center;color:#6b7280;font-size:0.85rem">참여 {int(row['고유학생수'])}명</div>
                        </div>""", unsafe_allow_html=True)

# ══════════════════════════════════════════════════
# TAB 3: 주차별 추이
# ══════════════════════════════════════════════════
if active_menu == menu_options[3]:
    start_date, end_date = period_filter_ui("t3")
    df = filter_period(df_valid, start_date, end_date)

    st.markdown("<div class='section-title'>📈 이번 주 vs 지난 주</div>", unsafe_allow_html=True)
    this_s,this_e = get_week_range(0); last_s,last_e = get_week_range(-1)
    df_this = filter_valid(filter_period(df_all,this_s,this_e))
    df_last = filter_valid(filter_period(df_all,last_s,last_e))
    this_cnt = df_this['이메일'].nunique() if not df_this.empty and '이메일' in df_this.columns else 0
    last_cnt = df_last['이메일'].nunique() if not df_last.empty and '이메일' in df_last.columns else 0

    c1,c2,c3,c4 = st.columns(4)
    with c1: st.metric("이번 주 학생",f"{this_cnt}명",delta=f"{this_cnt-last_cnt:+d}명")
    with c2: st.metric("이번 주 체크인",f"{len(df_this)}건")
    with c3: st.metric("지난 주 학생",f"{last_cnt}명")
    with c4: st.metric("지난 주 체크인",f"{len(df_last)}건")

    day_map = {0:'월',1:'화',2:'수',3:'목',4:'금'}
    def daily_cnt(d):
        if d.empty or '이메일' not in d.columns or '날짜' not in d.columns:
            return pd.DataFrame(columns=['요일번호','학생수','요일'])
        r = d.groupby(d['날짜'].dt.dayofweek)['이메일'].nunique().reset_index()
        r.columns = ['요일번호','학생수']; r['요일']=r['요일번호'].map(day_map)
        return r.sort_values('요일번호')

    fig = go.Figure()
    dc_this = daily_cnt(df_this); dc_last = daily_cnt(df_last)
    if not dc_this.empty:
        fig.add_trace(go.Scatter(x=dc_this['요일'],y=dc_this['학생수'],mode='lines+markers+text',
            name='이번 주',line=dict(color='#2d7ef7',width=3),marker=dict(size=10),
            text=dc_this['학생수'],textposition='top center'))
    if not dc_last.empty:
        fig.add_trace(go.Scatter(x=dc_last['요일'],y=dc_last['학생수'],mode='lines+markers+text',
            name='지난 주',line=dict(color='#94a3b8',width=2,dash='dash'),marker=dict(size=8),
            text=dc_last['학생수'],textposition='bottom center'))
    fig.update_layout(title="이번 주 vs 지난 주",plot_bgcolor='white',paper_bgcolor='white',
        legend=dict(orientation='h',y=1.1),height=340,margin=dict(t=50,b=20))
    fig.update_xaxes(gridcolor='#f3f4f6'); fig.update_yaxes(gridcolor='#f3f4f6')
    st.plotly_chart(fig, use_container_width=True)

    st.markdown("<div class='section-title'>선택 기간 일별 추이</div>", unsafe_allow_html=True)
    if df.empty or '날짜' not in df.columns:
        empty_state("선택 기간에 데이터가 없습니다.")
    else:
        daily = df.groupby('날짜')['이메일'].nunique().reset_index().rename(columns={'이메일':'학생수'}).sort_values('날짜')
        daily['날짜str'] = daily['날짜'].dt.strftime('%m/%d(%a)')
        fig2 = px.area(daily,x='날짜str',y='학생수',title="일별 참여 학생 수",color_discrete_sequence=['#2d7ef7'])
        fig2.update_traces(mode='lines+markers+text', text=daily['학생수'],
                           texttemplate='%{text}명', textposition='top center', cliponaxis=False)
        fig2.update_layout(plot_bgcolor='white',paper_bgcolor='white',height=280,margin=dict(t=60,b=20))
        st.plotly_chart(fig2, use_container_width=True)

    show_floor_attendance(df, df_seats)

# ══════════════════════════════════════════════════
# TAB 4: 학년·반별
# ══════════════════════════════════════════════════
if active_menu == menu_options[4]:
    start_date, end_date = period_filter_ui("t4")
    df = filter_period(df_valid, start_date, end_date)
    st.markdown("<div class='section-title'>🏫 학년·반별 출석 현황</div>", unsafe_allow_html=True)

    if df.empty or '학년' not in df.columns:
        empty_state("선택 기간에 데이터가 없습니다.")
    else:
        valid_g = sorted([int(g) for g in df['학년'].dropna().unique()
                          if is_valid(g) and str(g).replace('.0','').isdigit()])
        sel_grade = st.selectbox("학년 선택",["전체"]+[f"{g}학년" for g in valid_g])
        df_g = df if sel_grade=="전체" else df[df['학년']==int(sel_grade.replace('학년',''))]

        if df_g.empty:
            empty_state(f"{sel_grade} 데이터 없음")
        elif '반' in df_g.columns and '이메일' in df_g.columns:
            sm = df_g.groupby(['학년','반']).agg(체크인수=('이메일','count'),고유학생수=('이메일','nunique')).reset_index()
            sm['반명'] = sm.apply(lambda r: make_label(r['학년'],r['반']),axis=1)
            sm = sm[sm['반명']!='미확인'].sort_values(['학년','반'])
            cl,cr = st.columns([3,2])
            with cl:
                fig = px.bar(sm,x='반명',y='고유학생수',color='학년',text='고유학생수',
                             title="반별 참여 학생 수",color_continuous_scale='Blues')
                fig.update_traces(textposition='outside')
                fig.update_layout(plot_bgcolor='white',paper_bgcolor='white',
                                  height=360,margin=dict(t=40,b=20),coloraxis_showscale=False)
                st.plotly_chart(fig, use_container_width=True)
            with cr:
                st.markdown("**반별 상세**")
                st.dataframe(sm[['반명','체크인수','고유학생수']].rename(
                    columns={'반명':'반','체크인수':'체크인','고유학생수':'학생수'}),
                    use_container_width=True, height=360)

# ══════════════════════════════════════════════════
# TAB 5: 어학과별
# ══════════════════════════════════════════════════
if active_menu == menu_options[5]:
    start_date, end_date = period_filter_ui("t5")
    df = filter_period(df_valid, start_date, end_date)
    st.markdown("<div class='section-title'>🌍 어학과별 출석 현황</div>", unsafe_allow_html=True)

    if df.empty or '어학과' not in df.columns:
        empty_state("선택 기간에 데이터가 없습니다.")
    else:
        ds = df.groupby('어학과').agg(체크인수=('이메일','count'),고유학생수=('이메일','nunique'),
                                      운영일수=('날짜','nunique')).reset_index().sort_values('고유학생수',ascending=False)
        ds['1일평균'] = (ds['체크인수']/ds['운영일수'].replace(0,1)).round(1)
        cl,cr = st.columns(2)
        with cl:
            fig = px.pie(ds,names='어학과',values='고유학생수',title="어학과별 참여 비율",
                         color_discrete_sequence=px.colors.qualitative.Set2,hole=0.4)
            fig.update_traces(textinfo='label+value+percent',textfont_size=13)
            fig.update_layout(height=360,margin=dict(t=40,b=0),paper_bgcolor='white')
            st.plotly_chart(fig, use_container_width=True)
        with cr:
            fig2 = px.bar(ds,x='어학과',y='고유학생수',color='어학과',text='고유학생수',
                          title="어학과별 참여 학생 수",color_discrete_sequence=px.colors.qualitative.Set2)
            fig2.update_traces(textposition='outside',showlegend=False)
            fig2.update_layout(plot_bgcolor='white',paper_bgcolor='white',height=360,margin=dict(t=40,b=20))
            st.plotly_chart(fig2, use_container_width=True)
        if '날짜' in df.columns:
            dd = df.groupby(['날짜','어학과'])['이메일'].nunique().reset_index().rename(columns={'이메일':'학생수'})
            if not dd.empty:
                fig3 = px.line(dd,x='날짜',y='학생수',color='어학과',title="어학과별 일별 추이",
                               markers=True,text='학생수',color_discrete_sequence=px.colors.qualitative.Set2)
                fig3.update_traces(texttemplate='%{text}명', textposition='top center', cliponaxis=False)
                fig3.update_layout(plot_bgcolor='white',paper_bgcolor='white',height=320,margin=dict(t=40,b=20))
                st.plotly_chart(fig3, use_container_width=True)
        st.dataframe(ds, use_container_width=True)

# ══════════════════════════════════════════════════
# TAB 6: 담임용 조회 — 학생목록 연동 + 요일별 출석표
# ══════════════════════════════════════════════════
if active_menu == menu_options[6]:
    st.markdown("<div class='section-title'>👩‍🏫 담임용 우리 반 출석 조회</div>", unsafe_allow_html=True)

    valid_all_g = sorted([int(g) for g in df_valid['학년'].dropna().unique()
                          if is_valid(g) and str(g).replace('.0','').isdigit()]) \
                  if not df_valid.empty and '학년' in df_valid.columns else []

    if not valid_all_g:
        empty_state("유효한 학년 데이터가 없습니다.")
    else:
        if "t6_week_offset" not in st.session_state:
            st.session_state["t6_week_offset"] = 0

        hc1, hc2, hc3, hc4 = st.columns([1, 1, 2.5, 0.5])

        with hc1:
            sel_hg = st.selectbox("학년", [f"{g}학년" for g in valid_all_g], key='hgrade')
            h_gnum = int(sel_hg.replace('학년',''))

        with hc2:
            valid_hk = sorted([int(k) for k in df_valid[df_valid['학년']==h_gnum]['반'].dropna().unique()
                if is_valid(k) and str(k).replace('.0','').isdigit()]) if '반' in df_valid.columns else []
            if valid_hk:
                sel_hk = st.selectbox("반", [f"{k}반" for k in valid_hk], key='hklass')
                h_knum = int(sel_hk.replace('반',''))
            else:
                sel_hk = None; h_knum = None

        with hc3:
            ws, we = get_week_range(st.session_state["t6_week_offset"])
            week_label = f"{ws.month}/{ws.day}(월) ~ {we.month}/{we.day}(일)"
            st.markdown(f"<div style='font-size:12px;color:#6b7280;margin-bottom:6px'>조회 주간</div>", unsafe_allow_html=True)
            nav1, nav2, nav3 = st.columns([1,2,1])
            with nav1:
                if st.button("◀ 이전 주", use_container_width=True, key="t6_prev"):
                    st.session_state["t6_week_offset"] -= 1; st.rerun()
            with nav2:
                st.markdown(f"<div style='background:#f1f5f9;border-radius:8px;padding:7px 12px;text-align:center;font-size:13px;font-weight:600;color:#1d3a6e'>📅 {week_label}</div>", unsafe_allow_html=True)
            with nav3:
                if st.button("다음 주 ▶", use_container_width=True, key="t6_next"):
                    st.session_state["t6_week_offset"] += 1; st.rerun()

        with hc4:
            st.markdown("<div style='font-size:12px;color:#6b7280;margin-bottom:6px'>&nbsp;</div>", unsafe_allow_html=True)
            if st.button("🔄", use_container_width=True, key="t6_ref", help="새로고침"):
                st.cache_data.clear(); st.rerun()

        if not sel_hk or not h_knum:
            empty_state("반 데이터가 없습니다.")
        else:
            st.markdown("---")

            week_start = ws
            week_end   = we

            if not df_students.empty and '학년' in df_students.columns and '반' in df_students.columns:
                class_students = df_students[
                    (df_students['학년']==h_gnum) & (df_students['반']==h_knum)
                ].copy().sort_values('번호') if '번호' in df_students.columns else \
                df_students[(df_students['학년']==h_gnum) & (df_students['반']==h_knum)].copy()
            else:
                class_students = pd.DataFrame()

            df_week = df_valid[
                (df_valid['학년']==h_gnum) &
                (df_valid['반']==h_knum) &
                (df_valid['날짜'] >= pd.Timestamp(week_start)) &
                (df_valid['날짜'] <= pd.Timestamp(week_end))
            ].copy() if not df_valid.empty else pd.DataFrame()

            total_students    = len(class_students) if not class_students.empty else \
                                (df_week['이름'].nunique() if not df_week.empty and '이름' in df_week.columns else 0)
            attended_students = df_week['이름'].nunique() if not df_week.empty and '이름' in df_week.columns else 0
            not_attended      = max(0, total_students - attended_students)
            total_checkins    = len(df_week)

            m1,m2,m3,m4 = st.columns(4)
            with m1: st.metric("전체 학생", f"{total_students}명")
            with m2: st.metric("이번 주 참여", f"{attended_students}명")
            with m3: st.metric("미참여", f"{not_attended}명",
                               delta=f"-{not_attended}" if not_attended>0 else "0",
                               delta_color="inverse")
            with m4: st.metric("총 체크인", f"{total_checkins}건")

            st.markdown("---")

            dow_kor  = {0:'월',1:'화',2:'수',3:'목',4:'금'}
            week_days = []
            d = week_start
            while d <= week_end:
                if d.weekday() < 5:
                    week_days.append(d)
                d += timedelta(days=1)

            if not class_students.empty and '이름' in class_students.columns:
                if '번호' in class_students.columns:
                    student_rows = class_students[['번호','이름']].drop_duplicates().values.tolist()
                else:
                    student_rows = [[None, n] for n in class_students['이름'].unique()]
            elif not df_week.empty and '이름' in df_week.columns:
                if '번호' in df_week.columns:
                    student_rows = df_week[['번호','이름']].drop_duplicates().sort_values('번호').values.tolist()
                else:
                    student_rows = [[None, n] for n in df_week['이름'].unique()]
            else:
                student_rows = []

            # ★ 범례: '2~3교시' → '3교시'
            st.markdown(f"""
            <div style='display:flex;align-items:center;justify-content:space-between;margin-bottom:10px'>
              <div style='font-size:1.05rem;font-weight:700;color:#1d3a6e'>
                📋 {h_gnum}학년 {h_knum}반 — 학생별 요일·교시 출석 현황
              </div>
              <div style='display:flex;gap:8px;font-size:12px;align-items:center;flex-wrap:wrap'>
                <span style='background:#dbeafe;color:#1e40af;padding:2px 10px;border-radius:4px;font-weight:600'>1교시</span>
                <span style='background:#ede9fe;color:#5b21b6;padding:2px 10px;border-radius:4px;font-weight:600'>3교시</span>
                <span style='background:#d1fae5;color:#065f46;padding:2px 10px;border-radius:4px;font-weight:600'>둘 다</span>
                <span style='color:#9ca3af'>— 미참여</span>
              </div>
            </div>""", unsafe_allow_html=True)

            if not student_rows:
                empty_state("표시할 학생 데이터가 없습니다.")
            else:
                day_headers = ""
                for day in week_days:
                    dow_str  = dow_kor[day.weekday()]
                    date_str = f"{day.month}/{day.day}"
                    day_headers += f"<th style='padding:10px 6px;text-align:center;min-width:76px'>{dow_str}<br><span style='font-size:11px;opacity:0.8;font-weight:400'>{date_str}</span></th>"

                tbody_rows = ""
                for s_info in student_rows:
                    s_num  = s_info[0] if len(s_info) > 0 else None
                    s_name = s_info[1] if len(s_info) > 1 else ""

                    week_total = 0
                    row_cells  = ""

                    for day in week_days:
                        day_ts = pd.Timestamp(day)
                        if not df_week.empty and '날짜' in df_week.columns and '이름' in df_week.columns:
                            day_rec = df_week[(df_week['날짜']==day_ts) & (df_week['이름']==s_name)]
                            periods = set(day_rec['교시'].tolist()) if '교시' in day_rec.columns and not day_rec.empty else set()
                        else:
                            periods = set()

                        has_p1 = '1교시' in periods
                        # ★ '2~3교시' → '3교시' 로 통일
                        has_p2 = '3교시' in periods

                        if has_p1 and has_p2:
                            cell = "<span style='background:#d1fae5;color:#065f46;font-size:11px;padding:2px 8px;border-radius:4px;font-weight:600'>둘 다</span>"
                            week_total += 2
                        elif has_p1:
                            cell = "<span style='background:#dbeafe;color:#1e40af;font-size:11px;padding:2px 8px;border-radius:4px;font-weight:600'>1교시</span>"
                            week_total += 1
                        elif has_p2:
                            # ★ 셀 표시도 '3교시'
                            cell = "<span style='background:#ede9fe;color:#5b21b6;font-size:11px;padding:2px 8px;border-radius:4px;font-weight:600'>3교시</span>"
                            week_total += 1
                        else:
                            cell = "<span style='color:#d1d5db;font-size:14px'>—</span>"

                        row_cells += f"<td style='padding:10px 6px;text-align:center;border-bottom:1px solid #f3f4f6'>{cell}</td>"

                    if week_total == 0:
                        badge = f"<span style='background:#fef2f2;color:#991b1b;border:1px solid #fecaca;border-radius:12px;padding:2px 10px;font-size:11px;font-weight:600'>0회</span>"
                    elif week_total >= 8:
                        badge = f"<span style='background:#d1fae5;color:#065f46;border:1px solid #6ee7b7;border-radius:12px;padding:2px 10px;font-size:11px;font-weight:600'>{week_total}회 ⭐</span>"
                    else:
                        badge = f"<span style='background:#f0fdf4;color:#166534;border:1px solid #bbf7d0;border-radius:12px;padding:2px 10px;font-size:11px;font-weight:600'>{week_total}회</span>"

                    num_str = f"<span style='font-size:10px;color:#9ca3af;display:block'>{int(s_num)}번</span>" if s_num else ""
                    row_bg  = "#fef2f2" if week_total == 0 else "white"

                    tbody_rows += f"""<tr style='background:{row_bg}'>
                      <td style='padding:10px 14px;border-bottom:1px solid #f3f4f6;white-space:nowrap'>
                        {num_str}<span style='font-weight:600'>{s_name}</span>
                      </td>
                      {row_cells}
                      <td style='padding:10px 6px;text-align:center;border-bottom:1px solid #f3f4f6'>{badge}</td>
                    </tr>"""

                st.markdown(f"""
                <div style='overflow-x:auto;border-radius:16px;box-shadow:0 4px 24px rgba(26,47,90,0.08);margin-bottom:12px'>
                <table style='width:100%;border-collapse:collapse;font-size:13px'>
                  <thead>
                    <tr style='background:#1d3a6e;color:white'>
                      <th style='padding:12px 14px;text-align:left;min-width:90px'>학생</th>
                      {day_headers}
                      <th style='padding:10px 6px;text-align:center;min-width:72px'>주간 합계</th>
                    </tr>
                  </thead>
                  <tbody>{tbody_rows}</tbody>
                </table>
                </div>
                <div style='font-size:11px;color:#9ca3af;margin-bottom:16px'>
                  ⭐ 주간 8회 이상(1+3교시 모두) &nbsp;·&nbsp; 🔴 미참여 학생은 행 배경 연빨간색 &nbsp;·&nbsp; 학생목록 시트 기준
                </div>""", unsafe_allow_html=True)

            st.markdown("<div class='section-title'>📈 이번 주 일별 출석 추이</div>", unsafe_allow_html=True)
            if not df_week.empty and '날짜' in df_week.columns and '이메일' in df_week.columns:
                dc = df_week.groupby('날짜')['이메일'].nunique().reset_index().rename(columns={'이메일':'학생수'})
                dc['날짜str'] = dc['날짜'].dt.strftime('%m/%d(%a)')
                figc = px.bar(dc, x='날짜str', y='학생수',
                              title=f"{h_gnum}학년 {h_knum}반 일별 출석",
                              color_discrete_sequence=['#2d7ef7'], text='학생수')
                figc.update_traces(textposition='outside')
                figc.update_layout(plot_bgcolor='white', paper_bgcolor='white',
                                   height=260, margin=dict(t=40,b=20))
                st.plotly_chart(figc, use_container_width=True)
            else:
                empty_state("이번 주 출석 데이터가 없습니다.")

if needs_history:
    # ── 학생 개인 검색 ────────────────────────────────────
    st.markdown("---")
    st.markdown("<div class='section-title'>🔍 학생 개인 검색</div>", unsafe_allow_html=True)
    search = st.text_input("이름 또는 이메일로 검색", placeholder="예: 홍길동 또는 student@hyfl.hs.kr")
    if search and not df_valid.empty:
        mask = pd.Series([False]*len(df_valid), index=df_valid.index)
        if '이름'  in df_valid.columns: mask = mask | df_valid['이름'].astype(str).str.contains(search,na=False)
        if '이메일' in df_valid.columns: mask = mask | df_valid['이메일'].astype(str).str.contains(search,na=False)
        ds = df_valid[mask]
        if ds.empty:
            empty_state(f"'{search}' 검색 결과가 없습니다.")
        else:
            s1,s2,s3 = st.columns(3)
            with s1: st.metric("총 체크인",f"{len(ds)}건")
            with s2: st.metric("출석 일수",f"{ds['날짜'].nunique() if '날짜' in ds.columns else 0}일")
            with s3: st.metric("교시 종류",f"{ds['교시'].nunique() if '교시' in ds.columns else 0}종류")
            sc = [c for c in ['날짜','교시','좌석','학년','반','번호','이름','시간'] if c in ds.columns]
            st.dataframe(ds[sc].sort_values('날짜',ascending=False) if '날짜' in sc else ds[sc],
                         use_container_width=True, height=300)

