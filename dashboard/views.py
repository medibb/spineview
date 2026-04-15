from django.http import JsonResponse
from django.shortcuts import render, get_object_or_404
from django.conf import settings
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
import os
import csv
import math
import json
import tempfile
import time as time_module
from collections import deque
from datetime import datetime

from .forms import CSVUploadForm
from .services.csv_parser import parse_movella_csv, get_metadata
from .services.fe_calculator import calculate_fe_angles
from .services.statistics import calculate_statistics
from .services.sit_to_stand import analyze_sit_to_stand
from .services.inflection import analyze_inflection
from .services.quaternion import quaternion_to_euler


# ─── Live Streaming Buffer ───────────────────────────────────────
# Monitor buffer: always receives data, rolling window for real-time charts
_monitor_buffers = {
    'spine': deque(maxlen=6000),   # ~60s at 100Hz
    'pelvis': deque(maxlen=6000),
}
_monitor_total = {'spine': 0, 'pelvis': 0}  # cumulative count (never resets)
_monitor_active = False  # True when collector is pushing data

# Record buffer: only captures data between start/stop
_record_buffers = {
    'spine': [],
    'pelvis': [],
}
_record_status = 'idle'  # 'idle' | 'recording'
_record_start_time = None

try:
    from .models import Session, SensorSeries  # optional existing models
except Exception:
    Session = None
    SensorSeries = None


def _build_pelvis_lookup(pelvis_data):
    """Build a centisecond-keyed lookup dict from pelvis data.
    Returns dict mapping int(centiseconds) → pitch value.
    """
    lookup = {}
    for p in pelvis_data:
        cs = int(round(p['t'] * 100))
        lookup[cs] = p['v']
    return lookup


def _match_pelvis(lookup, t):
    """Find pelvis value matching time t, with ±10ms tolerance.
    Returns pitch value or None.
    """
    cs = int(round(t * 100))
    v = lookup.get(cs)
    if v is not None:
        return v
    v = lookup.get(cs - 1)
    if v is not None:
        return v
    return lookup.get(cs + 1)


def dashboard_home(request):
    # keep legacy dashboard if models exist
    if Session is not None:
        sessions = Session.objects.select_related("patient").order_by("-started_at")[:20]
    else:
        sessions = []
    return render(request, "dashboard/home.html", {"sessions": sessions})


def session_series_api(request, session_id: int):
    if Session is None:
        return JsonResponse({"error": "models not available"}, status=404)
    session = get_object_or_404(Session, id=session_id)
    series = SensorSeries.objects.filter(session=session).order_by("sensor_name")

    payload = {
        "session": {
            "id": session.id,
            "patient_mrn": session.patient.mrn,
            "started_at": session.started_at.isoformat(),
            "note": session.note,
        },
        "series": [
            {
                "sensor_name": s.sensor_name,
                "axis": s.axis,
                "sample_rate_hz": s.sample_rate_hz,
                "data": s.data_json,
            }
            for s in series
        ],
    }
    return JsonResponse(payload)


def _parse_dot_csv(path):
    """Parse an Xsens DOT CSV file located at `path`.

        Skips preamble/metadata until the header line starting with 'PacketCounter'.
        Returns lists: times (s) and FE angles (degrees) where FE is taken as the
        Tait-Bryan 'pitch' angle from the quaternion (w,x,y,z) using the convention:
      roll = atan2(2*(w*x + y*z), 1 - 2*(x*x + y*y))
      pitch = asin(clamp(2*(w*y - z*x), -1, 1))
      yaw = atan2(2*(w*z + x*y), 1 - 2*(y*y + z*z))
        Note: newer DOT CSVs use `SampleTimeFine` as microseconds since device start,
        so convert to seconds by dividing by 1_000_000.
    """
    if not os.path.exists(path):
        return [], []

    with open(path, newline="") as fh:
        lines = fh.readlines()

    header_idx = None
    for i, ln in enumerate(lines):
        if ln.strip().startswith("PacketCounter"):
            header_idx = i
            break
    if header_idx is None:
        return [], []

    reader = csv.DictReader(lines[header_idx:])
    times = []
    angles = []
    for row in reader:
        try:
            t_raw = float(row.get("SampleTimeFine", 0))
            w = float(row.get("Quat_W", 0))
            x = float(row.get("Quat_X", 0))
            y = float(row.get("Quat_Y", 0))
            z = float(row.get("Quat_Z", 0))
        except Exception:
            continue

        # Convert time to seconds. `SampleTimeFine` is provided in microseconds
        # (us) in the current CSVs, so divide by 1_000_000.
        t = t_raw / 1_000_000.0

        # compute pitch (FE) from quaternion
        t2 = 2.0 * (w * y - z * x)
        if t2 > 1.0:
            t2 = 1.0
        if t2 < -1.0:
            t2 = -1.0
        pitch = math.asin(t2)
        pitch_deg = math.degrees(pitch)

        times.append(t)
        angles.append(pitch_deg)

    return times, angles


def mvp_view(request):
    """Minimal single-page MVP: read sample CSVs, compute FE angles, and show Chart.js plot."""
    base = getattr(settings, "BASE_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    spine_path = os.path.join(base, "data", "spine_dot.csv")
    pelvis_path = os.path.join(base, "data", "pelvis_dot.csv")

    spine_t, spine_angles = _parse_dot_csv(spine_path)
    pelvis_t, pelvis_angles = _parse_dot_csv(pelvis_path)

    # Align lengths (use minimum length)
    n = min(len(spine_t), len(pelvis_t), len(spine_angles), len(pelvis_angles))
    times = spine_t[:n]
    spine_angles = spine_angles[:n]
    pelvis_angles = pelvis_angles[:n]
    relative = [s - p for s, p in zip(spine_angles, pelvis_angles)]

    context = {
        "times_json": json.dumps(times),
        "spine_json": json.dumps(spine_angles),
        "pelvis_json": json.dumps(pelvis_angles),
        "relative_json": json.dumps(relative),
    }
    return render(request, "dashboard/mvp.html", context)


# New Dashboard Views

def index(request):
    """Main dashboard page"""
    return render(request, 'dashboard/index.html')


@csrf_exempt
@require_http_methods(["POST"])
def upload_csv(request):
    """
    API endpoint for CSV file upload
    POST /api/upload/
    """
    try:
        form = CSVUploadForm(request.POST, request.FILES)

        if not form.is_valid():
            errors = []
            for field, error_list in form.errors.items():
                for error in error_list:
                    errors.append(f"{field}: {error}")
            return JsonResponse({
                'status': 'error',
                'errors': errors
            }, status=400)

        # Get uploaded files
        spine_file = request.FILES['spine_file']
        pelvis_file = request.FILES['pelvis_file']

        # Save files temporarily
        spine_temp = tempfile.NamedTemporaryFile(delete=False, suffix='.csv')
        pelvis_temp = tempfile.NamedTemporaryFile(delete=False, suffix='.csv')

        for chunk in spine_file.chunks():
            spine_temp.write(chunk)
        for chunk in pelvis_file.chunks():
            pelvis_temp.write(chunk)

        spine_temp.close()
        pelvis_temp.close()

        # Parse CSV files
        spine_df = parse_movella_csv(spine_temp.name)
        pelvis_df = parse_movella_csv(pelvis_temp.name)

        # Get metadata
        spine_meta = get_metadata(spine_df)
        pelvis_meta = get_metadata(pelvis_df)

        # Clean up temp files
        os.unlink(spine_temp.name)
        os.unlink(pelvis_temp.name)

        return JsonResponse({
            'status': 'success',
            'data': {
                'spine': {
                    'filename': spine_file.name,
                    'samples': spine_meta['total_samples'],
                    'duration_sec': spine_meta['duration_sec'],
                    'sample_rate': spine_meta['sample_rate'],
                },
                'pelvis': {
                    'filename': pelvis_file.name,
                    'samples': pelvis_meta['total_samples'],
                    'duration_sec': pelvis_meta['duration_sec'],
                    'sample_rate': pelvis_meta['sample_rate'],
                }
            }
        })

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def analyze_data(request):
    """
    API endpoint for data analysis
    POST /api/analyze/
    """
    try:
        # Get uploaded files from request
        spine_file = request.FILES.get('spine_file')
        pelvis_file = request.FILES.get('pelvis_file')

        if not spine_file or not pelvis_file:
            return JsonResponse({
                'status': 'error',
                'message': '척추와 골반 파일이 모두 필요합니다. (E006)'
            }, status=400)

        # Validate file extensions
        if not spine_file.name.endswith('.csv'):
            return JsonResponse({
                'status': 'error',
                'message': f'척추 파일은 CSV 형식이어야 합니다. 현재: {spine_file.name} (E001)'
            }, status=400)

        if not pelvis_file.name.endswith('.csv'):
            return JsonResponse({
                'status': 'error',
                'message': f'골반 파일은 CSV 형식이어야 합니다. 현재: {pelvis_file.name} (E001)'
            }, status=400)

        # Validate file sizes (max 50MB)
        max_size = 50 * 1024 * 1024
        if spine_file.size > max_size:
            return JsonResponse({
                'status': 'error',
                'message': f'척추 파일이 너무 큽니다. 최대 크기: 50MB (E002)'
            }, status=400)

        if pelvis_file.size > max_size:
            return JsonResponse({
                'status': 'error',
                'message': f'골반 파일이 너무 큽니다. 최대 크기: 50MB (E002)'
            }, status=400)

        # Parse CSV files with detailed error handling
        try:
            spine_df = parse_movella_csv(spine_file)
        except ValueError as e:
            return JsonResponse({
                'status': 'error',
                'message': f'척추 파일 파싱 오류: {str(e)} (E004)'
            }, status=400)
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'척추 파일 읽기 오류: {str(e)} (E004)'
            }, status=400)

        try:
            pelvis_df = parse_movella_csv(pelvis_file)
        except ValueError as e:
            return JsonResponse({
                'status': 'error',
                'message': f'골반 파일 파싱 오류: {str(e)} (E004)'
            }, status=400)
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'골반 파일 읽기 오류: {str(e)} (E004)'
            }, status=400)

        # Validate minimum data requirements
        if len(spine_df) < 100:
            return JsonResponse({
                'status': 'error',
                'message': f'척추 데이터가 부족합니다. 최소 100행 필요, 현재 {len(spine_df)}행 (E003)'
            }, status=400)

        if len(pelvis_df) < 100:
            return JsonResponse({
                'status': 'error',
                'message': f'골반 데이터가 부족합니다. 최소 100행 필요, 현재 {len(pelvis_df)}행 (E003)'
            }, status=400)

        # Calculate FE angles
        try:
            fe_data = calculate_fe_angles(spine_df, pelvis_df)
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'각도 계산 오류: {str(e)} (E007)'
            }, status=500)

        # Calculate squat analysis statistics
        try:
            statistics = calculate_statistics(
                fe_data['time_series'],
                fe_data['angular_velocity'],
                fe_data['acceleration']
            )
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'통계 계산 오류: {str(e)} (E008)'
            }, status=500)

        # Calculate sit-to-stand analysis
        try:
            sit_to_stand_analysis = analyze_sit_to_stand(spine_df, pelvis_df)
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'앉았다 일어서기 분석 오류: {str(e)} (E009)'
            }, status=500)

        # Calculate inflection analysis (ver1 style: PPA, LL, inflection points)
        inflection_analysis = None
        try:
            ts = fe_data['time_series']
            inflection_analysis = analyze_inflection(
                lumbar_pitch=ts['spine_fe'],
                pelvis_pitch=ts['pelvis_fe'],
                time_sec=ts['time'],
            )
        except Exception as e:
            # Non-fatal: inflection analysis is optional
            inflection_analysis = {'error': str(e)}

        # Prepare response with all analyses
        response_data = {
            'status': 'success',
            'data': {
                # Inflection analysis (ver1 style: PPA, LL, smoothing, inflection points)
                'inflection_analysis': inflection_analysis,
                # Squat analysis (existing functionality)
                'squat_analysis': {
                    'time_series': fe_data['time_series'],
                    'angular_velocity': fe_data['angular_velocity'],
                    'acceleration': fe_data['acceleration'],
                    'statistics': statistics,
                },
                # Sit-to-stand analysis (new functionality)
                'sit_to_stand_analysis': sit_to_stand_analysis,
                # Shared metadata
                'metadata': {
                    **fe_data['metadata'],
                    'spine_file': spine_file.name,
                    'pelvis_file': pelvis_file.name,
                }
            }
        }

        return JsonResponse(response_data)

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': f'서버 오류: {str(e)} (E999)'
        }, status=500)


# ─── Live Streaming API ──────────────────────────────────────────

@csrf_exempt
@require_http_methods(["POST"])
def stream_push(request):
    """
    POST /api/stream/push/
    Collector pushes sensor samples here.
    Data always goes to monitor buffer (for real-time charts).
    If recording, also appends to record buffer (for analysis).
    """
    global _monitor_active

    try:
        body = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON'}, status=400)

    sensor = body.get('sensor')
    if sensor not in ('spine', 'pelvis'):
        return JsonResponse({'status': 'error', 'message': 'sensor must be "spine" or "pelvis"'}, status=400)

    samples = body.get('samples', [])
    if not samples:
        return JsonResponse({'status': 'error', 'message': 'No samples provided'}, status=400)

    global _monitor_total
    mon_buf = _monitor_buffers[sensor]

    for s in samples:
        try:
            t = float(s['t'])
            qw = float(s.get('qw', 1))
            qx = float(s.get('qx', 0))
            qy = float(s.get('qy', 0))
            qz = float(s.get('qz', 0))

            # Quaternion → Pitch (Flexion-Extension)
            pitch_arg = 2.0 * (qw * qy - qz * qx)
            pitch_arg = max(-1.0, min(1.0, pitch_arg))
            pitch_deg = math.degrees(math.asin(pitch_arg))

            point = {'t': t, 'v': round(pitch_deg, 3)}

            # Always add to monitor buffer (real-time chart)
            mon_buf.append(point)
            _monitor_total[sensor] += 1

            # If recording, also add to record buffer (for analysis)
            if _record_status == 'recording':
                _record_buffers[sensor].append(point)

        except (KeyError, ValueError, TypeError):
            continue

    _monitor_active = True

    return JsonResponse({
        'status': 'ok',
        'recording': _record_status == 'recording',
        'received': len(samples),
        'buffer_size': {
            'monitor': {
                'spine': len(_monitor_buffers['spine']),
                'pelvis': len(_monitor_buffers['pelvis']),
            },
            'record': {
                'spine': len(_record_buffers['spine']),
                'pelvis': len(_record_buffers['pelvis']),
            },
        }
    })


@csrf_exempt
@require_http_methods(["GET"])
def stream_latest(request):
    """
    GET /api/stream/latest/?since=<timestamp>
    Browser polls this every 1 second.
    Returns new monitor data for real-time charts.
    Also reports recording status and record count.
    """
    since = float(request.GET.get('since', 0))

    spine_data = [p for p in _monitor_buffers['spine'] if p['t'] > since]
    pelvis_data = [p for p in _monitor_buffers['pelvis'] if p['t'] > since]

    # Compute LL for new data points (only build lookup from new pelvis data)
    ll_data = []
    if spine_data and pelvis_data:
        pelvis_lookup = _build_pelvis_lookup(pelvis_data)
        for sp in spine_data:
            pv = _match_pelvis(pelvis_lookup, sp['t'])
            if pv is not None:
                ll_val = 180 - sp['v'] + pv
                ll_data.append({'t': sp['t'], 'v': round(ll_val, 3)})

    # Recording elapsed time
    rec_elapsed = 0
    if _record_start_time:
        rec_elapsed = round(time_module.time() - _record_start_time, 1)

    return JsonResponse({
        'monitor_active': _monitor_active,
        'recording': _record_status == 'recording',
        'record_elapsed_sec': rec_elapsed,
        'spine': spine_data,
        'pelvis': pelvis_data,
        'll': ll_data,
        'monitor_total': {
            'spine': _monitor_total['spine'],
            'pelvis': _monitor_total['pelvis'],
        },
        'record_total': {
            'spine': len(_record_buffers['spine']),
            'pelvis': len(_record_buffers['pelvis']),
        },
    })


@csrf_exempt
@require_http_methods(["POST"])
def stream_start(request):
    """
    POST /api/stream/start/
    Start recording. Monitor keeps running; record buffer starts fresh.
    """
    global _record_status, _record_start_time

    _record_buffers['spine'] = []
    _record_buffers['pelvis'] = []
    _record_status = 'recording'
    _record_start_time = time_module.time()

    return JsonResponse({'status': 'recording'})


@csrf_exempt
@require_http_methods(["POST"])
def stream_stop(request):
    """
    POST /api/stream/stop/
    Stop recording. Analyze the recorded segment and return results.
    Monitor buffer is NOT cleared — charts keep updating.
    """
    global _record_status, _record_start_time

    spine_rec = list(_record_buffers['spine'])
    pelvis_rec = list(_record_buffers['pelvis'])

    # Compute LL series for recorded segment
    ll_rec = []
    pelvis_lookup = _build_pelvis_lookup(pelvis_rec)
    for sp in spine_rec:
        pv = _match_pelvis(pelvis_lookup, sp['t'])
        if pv is not None:
            ll_val = 180 - sp['v'] + pv
            ll_rec.append({'t': sp['t'], 'v': round(ll_val, 3)})

    elapsed = 0
    if _record_start_time:
        elapsed = round(time_module.time() - _record_start_time, 1)

    # Run inflection analysis on recorded data
    inflection_result = None
    if spine_rec and pelvis_rec:
        aligned_t = []
        aligned_spine = []
        aligned_pelvis = []
        for sp in spine_rec:
            pv = _match_pelvis(pelvis_lookup, sp['t'])
            if pv is not None:
                aligned_t.append(sp['t'])
                aligned_spine.append(sp['v'])
                aligned_pelvis.append(pv)

        if len(aligned_t) > 10:
            try:
                inflection_result = analyze_inflection(
                    lumbar_pitch=aligned_spine,
                    pelvis_pitch=aligned_pelvis,
                    time_sec=aligned_t,
                )
            except Exception as e:
                inflection_result = {'error': str(e)}

    # ── Save CSV data + analysis JSON ──
    saved_files = {}
    if spine_rec or pelvis_rec:
        base = getattr(settings, 'BASE_DIR',
                       os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        save_dir = os.path.join(base, 'data', 'recordings')
        os.makedirs(save_dir, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')

        # 1) Save raw data CSV
        csv_path = os.path.join(save_dir, f'recording_{timestamp}.csv')
        with open(csv_path, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['time_sec', 'spine_pitch', 'pelvis_pitch', 'lumbar_lordosis'])

            pelvis_lookup_csv = _build_pelvis_lookup(pelvis_rec)
            for sp in spine_rec:
                pv = _match_pelvis(pelvis_lookup_csv, sp['t'])
                ll_v = ''
                if pv is not None:
                    ll_v = round(180 - sp['v'] + pv, 3)
                writer.writerow([sp['t'], sp['v'], pv if pv is not None else '', ll_v])

        saved_files['csv'] = f'data/recordings/recording_{timestamp}.csv'

        # 2) Save analysis result JSON
        if inflection_result and 'error' not in inflection_result:
            analysis_out = {
                'timestamp': timestamp,
                'elapsed_sec': elapsed,
                'total_samples': {
                    'spine': len(spine_rec),
                    'pelvis': len(pelvis_rec),
                },
                'ppa': inflection_result.get('ppa'),
                'll_initial': inflection_result.get('ll_initial'),
                'll_final': inflection_result.get('ll_final'),
                'sppt_i': inflection_result.get('sppt_i'),
                'sppt_e': inflection_result.get('sppt_e'),
            }
            json_path = os.path.join(save_dir, f'analysis_{timestamp}.json')
            with open(json_path, 'w') as f:
                json.dump(analysis_out, f, indent=2, ensure_ascii=False)

            saved_files['analysis'] = f'data/recordings/analysis_{timestamp}.json'

    # Clear record buffers (monitor keeps running)
    _record_buffers['spine'] = []
    _record_buffers['pelvis'] = []
    _record_status = 'idle'
    _record_start_time = None

    return JsonResponse({
        'status': 'stopped',
        'elapsed_sec': elapsed,
        'spine': spine_rec,
        'pelvis': pelvis_rec,
        'll': ll_rec,
        'total': {
            'spine': len(spine_rec),
            'pelvis': len(pelvis_rec),
        },
        'inflection_analysis': inflection_result,
        'saved_files': saved_files,
    })
