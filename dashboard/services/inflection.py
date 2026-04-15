"""
inflection.py
연구(research/pelvictilt)의 분석 알고리즘을 ver2 서비스 모듈로 이식.
- 가우시안 스무딩 + 변곡점 검출
- PPA (후방골반각) 계산
- LL (요추전만) 계산
척추(Lumbar) Pitch + 골반(Pelvis) Pitch 기준.
"""

import math


def gaussian_smooth(data, sigma=1):
    """가우시안 스무딩 (scipy 없이 순수 Python 구현)."""
    if not data:
        return data

    radius = max(1, int(math.ceil(sigma * 3)))
    kernel = []
    for i in range(-radius, radius + 1):
        kernel.append(math.exp(-0.5 * (i / sigma) ** 2))
    k_sum = sum(kernel)
    kernel = [k / k_sum for k in kernel]

    n = len(data)
    result = []
    for i in range(n):
        val = 0.0
        for j, w in enumerate(kernel):
            idx = i + j - radius
            idx = max(0, min(n - 1, idx))
            val += data[idx] * w
        result.append(val)
    return result


def compute_gradient(data):
    """numpy.gradient와 동일한 중앙차분 그래디언트."""
    n = len(data)
    if n < 2:
        return [0.0] * n
    grad = [0.0] * n
    grad[0] = data[1] - data[0]
    grad[-1] = data[-1] - data[-2]
    for i in range(1, n - 1):
        grad[i] = (data[i + 1] - data[i - 1]) / 2.0
    return grad


def detect_inflection_points(values):
    """
    가우시안 스무딩 후 gradient 부호 변화 지점(변곡점) 인덱스 반환.
    """
    smoothed = gaussian_smooth(values, sigma=1)
    grad = compute_gradient(smoothed)

    inflections = []
    for i in range(len(grad) - 1):
        sign_curr = (grad[i] > 0) - (grad[i] < 0)
        sign_next = (grad[i + 1] > 0) - (grad[i + 1] < 0)
        if sign_curr != sign_next and sign_curr != 0 and sign_next != 0:
            inflections.append(i)

    return inflections


def find_movement_start(values, threshold=0.5):
    """운동 시작점 검출: baseline 대비 threshold 이상 벗어나는 첫 인덱스."""
    if not values:
        return 0
    baseline = values[0]
    for i, v in enumerate(values):
        if abs(v - baseline) > threshold:
            return i
    return len(values)


def find_initial_and_final(inflections, movement_start):
    """
    운동 시작점 이후의 변곡점 중 SPPT-I(첫번째)와 SPPT-E(두번째) 반환.
    """
    active = [idx for idx in inflections if idx >= movement_start]
    if len(active) < 2:
        return None, None
    return active[0], active[1]


def analyze_inflection(lumbar_pitch, pelvis_pitch, time_sec):
    """
    ver1 스타일 분석: 가우시안 스무딩 + 변곡점 + PPA + LL

    Args:
        lumbar_pitch: 요추 Pitch(FE) 값 리스트 (degrees)
        pelvis_pitch: 골반 Pitch(FE) 값 리스트 (degrees)
        time_sec: 시간 리스트 (seconds)

    Returns:
        dict: 분석 결과
    """
    if not lumbar_pitch or not pelvis_pitch or not time_sec:
        return None

    # list로 변환 (numpy array 대응)
    if hasattr(lumbar_pitch, 'tolist'):
        lumbar_pitch = lumbar_pitch.tolist()
    if hasattr(pelvis_pitch, 'tolist'):
        pelvis_pitch = pelvis_pitch.tolist()
    if hasattr(time_sec, 'tolist'):
        time_sec = time_sec.tolist()

    # 가우시안 스무딩
    smoothed_lumbar = gaussian_smooth(lumbar_pitch, sigma=1)
    smoothed_pelvis = gaussian_smooth(pelvis_pitch, sigma=1)

    # 골반 기준 변곡점 검출
    inflections = detect_inflection_points(pelvis_pitch)

    # 운동 시작점 검출
    movement_start = find_movement_start(pelvis_pitch, threshold=0.5)

    # SPPT-I / SPPT-E 검출
    sppt_i_idx, sppt_e_idx = find_initial_and_final(inflections, movement_start)

    # 스무딩된 데이터
    smoothed_lumbar_z = [{"t": round(time_sec[i], 4), "v": round(smoothed_lumbar[i], 4)}
                         for i in range(len(time_sec))]
    smoothed_pelvis_z = [{"t": round(time_sec[i], 4), "v": round(smoothed_pelvis[i], 4)}
                         for i in range(len(time_sec))]

    # 원시 데이터
    raw_lumbar_z = [{"t": round(time_sec[i], 4), "v": round(lumbar_pitch[i], 4)}
                    for i in range(len(time_sec))]
    raw_pelvis_z = [{"t": round(time_sec[i], 4), "v": round(pelvis_pitch[i], 4)}
                    for i in range(len(time_sec))]

    # 변곡점 좌표 (운동 시작 이후만)
    inflection_data = [{"t": round(time_sec[idx], 4), "v": round(smoothed_pelvis[idx], 4)}
                       for idx in inflections if idx >= movement_start]

    # LL 시계열: 180 - lumbar_pitch + pelvis_pitch
    min_len = min(len(smoothed_lumbar), len(smoothed_pelvis))
    ll_series = []
    for i in range(min_len):
        ll_val = 180 - smoothed_lumbar[i] + smoothed_pelvis[i]
        ll_series.append({"t": round(time_sec[i], 4), "v": round(ll_val, 2)})

    result = {
        "raw_lumbar_z": raw_lumbar_z,
        "raw_pelvis_z": raw_pelvis_z,
        "smoothed_lumbar_z": smoothed_lumbar_z,
        "smoothed_pelvis_z": smoothed_pelvis_z,
        "inflection_points": inflection_data,
        "sppt_i": None,
        "sppt_e": None,
        "ppa": None,
        "ll_initial": None,
        "ll_final": None,
        "ll_series": ll_series,
    }

    if sppt_i_idx is not None and sppt_e_idx is not None:
        result["sppt_i"] = {
            "t": round(time_sec[sppt_i_idx], 4),
            "v": round(smoothed_pelvis[sppt_i_idx], 4),
        }
        result["sppt_e"] = {
            "t": round(time_sec[sppt_e_idx], 4),
            "v": round(smoothed_pelvis[sppt_e_idx], 4),
        }

        # PPA = pelvis[SPPT-E] - pelvis[SPPT-I]
        ppa = smoothed_pelvis[sppt_e_idx] - smoothed_pelvis[sppt_i_idx]
        result["ppa"] = round(ppa, 4)

        # LL = 180 - lumbar + pelvis
        ll_i = 180 - smoothed_lumbar[sppt_i_idx] + smoothed_pelvis[sppt_i_idx]
        ll_f = 180 - smoothed_lumbar[sppt_e_idx] + smoothed_pelvis[sppt_e_idx]
        result["ll_initial"] = round(ll_i, 2)
        result["ll_final"] = round(ll_f, 2)

    return result
