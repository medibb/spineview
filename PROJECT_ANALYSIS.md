# SpineView Ver2 - 프로젝트 분석서

## 1. 프로젝트 개요

| 항목 | 내용 |
|------|------|
| **프로젝트명** | PNUH 요추-골반 동작분석 (SpineView Ver2) |
| **목적** | IMU 센서(Movella DOT)를 이용한 척추/골반 움직임의 실시간 모니터링 및 임상 분석 |
| **프레임워크** | Django 5.2.9 (Python 3.12) |
| **배포 방식** | Docker (docker-compose) |
| **데이터베이스** | PostgreSQL 16 (운영) / SQLite (로컬 개발) |
| **프론트엔드** | Tailwind CSS (CDN) + Plotly.js (차트) |
| **타임존** | Asia/Seoul |

---

## 2. 디렉터리 구조

```
spineview_ver2/
├── config/                     # Django 프로젝트 설정
│   ├── settings.py             # 메인 설정 (DB, 미들웨어, 앱 등)
│   ├── urls.py                 # 루트 URL 라우팅
│   ├── wsgi.py                 # WSGI 엔트리포인트
│   └── asgi.py                 # ASGI 엔트리포인트
│
├── dashboard/                  # 메인 Django 앱
│   ├── models.py               # DB 모델 (Patient, Session, SensorSeries)
│   ├── views.py                # 뷰 함수 (페이지 렌더링 + REST API)
│   ├── urls.py                 # 앱 URL 라우팅
│   ├── forms.py                # CSV 업로드 폼 + 검증
│   ├── admin.py                # Django Admin 등록
│   ├── services/               # 비즈니스 로직 서비스 레이어
│   │   ├── csv_parser.py       # Movella DOT CSV 파싱 + 데이터 동기화
│   │   ├── quaternion.py       # 쿼터니언 → 오일러 각도 변환
│   │   ├── fe_calculator.py    # 굴곡-신전(FE) 각도 계산
│   │   ├── statistics.py       # 통계 분석 + 협응 분석
│   │   ├── sit_to_stand.py     # 앉았다 일어서기 분석
│   │   └── inflection.py       # 변곡점 분석 (PPA, LL, 가우시안 스무딩)
│   │
│   ├── templates/dashboard/    # HTML 템플릿
│   │   ├── base.html           # 기본 레이아웃 (헤더, 푸터, JS 로드)
│   │   ├── index.html          # 메인 대시보드 페이지
│   │   ├── home.html           # 레거시 대시보드
│   │   ├── mvp.html            # MVP 뷰 (샘플 CSV 기반)
│   │   ├── sit_to_stand.html   # 앉았다 일어서기 분석 컴포넌트
│   │   └── components/         # 재사용 컴포넌트
│   │       ├── upload.html     # 파일 업로드 UI
│   │       └── statistics.html # 통계 요약 테이블
│   │
│   └── management/commands/
│       └── seed_demo.py        # 데모 데이터 시드 커맨드
│
├── static/                     # 정적 파일
│   ├── css/custom.css          # 커스텀 CSS (탭, 인쇄, 드롭존 등)
│   ├── dashboard/mvp.css       # MVP 페이지 전용 CSS
│   └── js/
│       ├── tabs.js             # 탭 전환 로직
│       ├── upload.js           # 파일 업로드 + 분석 요청 핸들러
│       ├── charts.js           # 스쿼트 분석 차트 (Plotly)
│       ├── inflection-charts.js# 연구기반 분석 차트
│       ├── live-charts.js      # 실시간 스트리밍 차트
│       └── sit-to-stand-charts.js # 앉았다 일어서기 차트
│
├── tools/
│   └── dot_collector.py        # BLE 센서 데이터 수집기 (독립 실행)
│
├── data/                       # 샘플 CSV 데이터
│   ├── spine_dot.csv           # 척추 센서 샘플 데이터
│   └── pelvis_dot.csv          # 골반 센서 샘플 데이터
│
├── uploads/                    # 업로드 파일 저장 (MEDIA_ROOT)
├── Dockerfile                  # Python 3.12-slim 기반 이미지
├── docker-compose.yml          # PostgreSQL + Django 서비스 정의
├── requirements.txt            # Python 패키지 의존성
├── manage.py                   # Django CLI
└── .gitignore                  # Git 제외 패턴
```

---

## 3. 기술 스택

### 3.1 백엔드
| 패키지 | 버전 | 용도 |
|--------|------|------|
| Django | 5.2.9 | 웹 프레임워크 |
| psycopg | 3.2.x | PostgreSQL 드라이버 |
| dj-database-url | 2.2.x | DATABASE_URL 환경변수 파싱 |
| pandas | 2.3.3 | CSV 데이터 처리 및 DataFrame 연산 |
| numpy | 2.2.6 | 수치 연산 (각도 계산, 통계) |
| scipy | 1.15.1 | 과학 연산 (Rotation, 통계 검정, 회귀분석) |
| openpyxl | 3.1.5 | Excel 파일 지원 |

### 3.2 프론트엔드
| 라이브러리 | 용도 |
|------------|------|
| Tailwind CSS (CDN) | UI 스타일링 |
| Plotly.js (CDN) | 인터랙티브 차트 렌더링 |

### 3.3 인프라
| 구성 요소 | 설명 |
|-----------|------|
| Docker | Python 3.12-slim 기반 컨테이너 |
| docker-compose | PostgreSQL 16 + Django 웹 서버 |
| PostgreSQL 16 | 운영 데이터베이스 (볼륨 영속화) |

---

## 4. 데이터베이스 모델

```
Patient (환자)
├── mrn: CharField(64, unique)    # 의료기록번호
└── name: CharField(128, blank)   # 환자명

Session (측정 세션)
├── patient: FK → Patient         # 환자 참조
├── started_at: DateTimeField     # 세션 시작 시각
└── note: CharField(255, blank)   # 메모

SensorSeries (센서 시계열)
├── session: FK → Session         # 세션 참조
├── sensor_name: CharField(32)    # IMU_A / IMU_B
├── axis: CharField(8, default="z")  # 축
├── sample_rate_hz: Integer(100)  # 샘플레이트
└── data_json: JSONField          # [{"t":0.00,"v":0.12}, ...]
```

---

## 5. URL 라우팅 및 API 엔드포인트

### 5.1 페이지 라우팅

| URL | 뷰 함수 | 설명 |
|-----|---------|------|
| `/` | `index` | 메인 대시보드 (탭 기반) |
| `/legacy/` | `dashboard_home` | 레거시 대시보드 |
| `/mvp/` | `mvp_view` | MVP 뷰 (샘플 CSV 사용) |
| `/admin/` | Django Admin | 관리자 인터페이스 |

### 5.2 REST API

| Method | URL | 설명 |
|--------|-----|------|
| `POST` | `/api/upload/` | CSV 파일 업로드 + 메타데이터 반환 |
| `POST` | `/api/analyze/` | CSV 파일 분석 (전체 분석 파이프라인) |
| `GET` | `/api/sessions/<id>/series/` | 세션 센서 데이터 조회 |
| `POST` | `/api/stream/push/` | 실시간 센서 데이터 수신 (수집기→서버) |
| `GET` | `/api/stream/latest/?since=<ts>` | 실시간 차트용 최신 데이터 폴링 |
| `POST` | `/api/stream/start/` | 녹화 시작 |
| `POST` | `/api/stream/stop/` | 녹화 종료 + 분석 + CSV/JSON 저장 |

---

## 6. 핵심 분석 파이프라인

### 6.1 데이터 흐름 (파일 업로드 모드)

```
CSV 업로드 (spine + pelvis)
    │
    ▼
[csv_parser.py] parse_movella_csv()
    │  - 헤더 정리, 타입 변환, NaN 제거
    │  - 쿼터니언 정규화 (|q| ≈ 1)
    ▼
[csv_parser.py] synchronize_dataframes()
    │  - 공통 시간 범위 필터링
    │  - 보간(interpolation)으로 타임스탬프 정렬
    ▼
[fe_calculator.py] calculate_fe_angles()
    │  - 쿼터니언 → 오일러 변환 (Roll, Pitch, Yaw)
    │  - Pitch = 굴곡-신전(FE) 각도
    │  - Relative FE = Spine FE - Pelvis FE
    ▼
┌───────────────────┬──────────────────────┬────────────────────────┐
│                   │                      │                        │
▼                   ▼                      ▼                        ▼
[statistics.py]    [sit_to_stand.py]     [inflection.py]        결과 JSON
 - ROM, Mean, Std   - 요추전만 각도        - 가우시안 스무딩         응답
 - 각속도 통계       - 골반 회전            - 변곡점 검출
 - 가속도 통계       - 몸통 전방경사         - PPA 계산
 - 협응 분석 (R²)    - 점수 산출 (0-100)    - LL 계산
 - 분포 분석         - Hip Hinge Score      - SPPT-I / SPPT-E
 - 정규성 검정       - Lordosis Score
```

### 6.2 데이터 흐름 (실시간 스트리밍 모드)

```
Movella DOT 센서 (BLE)
    │
    ▼
[dot_collector.py] BLE 연결 + 데이터 수집
    │  - 쿼터니언 (w, x, y, z) 추출
    │  - 1초 배치로 HTTP POST
    ▼
[views.py] stream_push()
    │  - 쿼터니언 → Pitch 변환
    │  - Monitor 버퍼 (deque, 60초 롤링)
    │  - Record 버퍼 (녹화 중일 때만)
    ▼
[views.py] stream_latest()        [views.py] stream_stop()
    │  - 브라우저가 1초 간격 폴링      │  - 녹화 데이터 분석
    │  - 신규 데이터만 반환             │  - CSV + JSON 파일 저장
    ▼                                 │  - 변곡점 분석 실행
프론트엔드 실시간 차트 갱신            ▼
                                   분석 결과 반환
```

---

## 7. 분석 모듈 상세

### 7.1 쿼터니언 → 오일러 변환 (`quaternion.py`)
- **회전 순서**: ZYX (항공우주 컨벤션)
- **핵심 수식**:
  - Roll = atan2(2(qw·qx + qy·qz), 1 - 2(qx² + qy²))
  - **Pitch = asin(2(qw·qy - qz·qx))** ← 굴곡-신전(FE)
  - Yaw = atan2(2(qw·qz + qx·qy), 1 - 2(qy² + qz²))
- gimbal lock 방지를 위해 asin 인자를 [-1, 1]로 클리핑

### 7.2 굴곡-신전 각도 계산 (`fe_calculator.py`)
- Spine FE, Pelvis FE, Relative FE(= Spine - Pelvis)
- ROM (Range of Motion) = max - min
- 각속도(Gyr) 및 가속도(Acc) 메트릭 추출

### 7.3 통계 분석 (`statistics.py`)
- **기본 통계**: ROM, Mean, Std, Max, Min
- **각속도 통계**: Peak, Mean, RMS
- **가속도 통계**: Magnitude, Jerk (가속도 미분)
- **협응 분석**: 선형회귀, R², Pearson 상관, 기여도 비율
- **분포 분석**: 히스토그램, 사분위수, Shapiro-Wilk 정규성 검정
- **교차상관**: 두 신호 간 시차(lag) 분석

### 7.4 앉았다 일어서기 분석 (`sit_to_stand.py`)
- **요추전만 (Lordosis)**: Spine FE - Pelvis FE, 목표 ≤0°
- **골반 회전 (Hip Hinge)**: 골반 pitch ROM, 최적 범위 30-60°
- **몸통 전방경사 (Trunk Lean)**: 척추 pitch 절대값, 최적 peak 20-45°
- **점수 체계** (각 0-100점):
  - Lordosis Score: 목표 범위 내 프레임 비율
  - Hip Hinge Score: 최적 회전 범위 달성도
  - Trunk Lean Score: peak 적절성 + 타이밍 + 부드러움

### 7.5 변곡점 분석 (`inflection.py`)
- 연구(pelvictilt) 알고리즘 이식
- **가우시안 스무딩**: 순수 Python 구현 (sigma=1, radius=3σ)
- **변곡점 검출**: gradient 부호 변화 지점
- **SPPT-I / SPPT-E**: 운동 시작 이후 첫 두 변곡점
- **PPA (후방골반각)**: pelvis[SPPT-E] - pelvis[SPPT-I]
- **LL (요추전만)**: 180 - lumbar_pitch + pelvis_pitch

---

## 8. 프론트엔드 구조

### 8.1 탭 구성 (메인 대시보드)

| 탭 | 기능 | 데이터 소스 |
|----|------|-------------|
| **실시간** | 센서 스트리밍 차트 + 녹화 | Streaming API 폴링 |
| **연구기반 분석** | PPA, LL, 변곡점, 스무딩 차트 | CSV 업로드 또는 녹화 결과 |
| **스쿼트 분석** | FE 시계열, 각속도, 가속도, 통계, 협응 | CSV 업로드 |
| **앉았다 일어서기** | Lordosis, Hip Hinge, Trunk Lean 점수 | CSV 업로드 |

### 8.2 차트 라이브러리
- **Plotly.js**: 모든 차트에 사용 (인터랙티브 줌/팬, 호버 툴팁)
- 반응형 레이아웃 (Tailwind CSS grid)
- 인쇄 모드 지원 (A4 가로, 비필수 요소 숨김)

### 8.3 파일 업로드
- Drag & Drop 지원
- CSV 형식 검증 (확장자, 파일 크기 50MB)
- 실시간 상태 표시 (파일명, 샘플수, 측정시간)
- 분석 완료 시 자동으로 연구기반 분석 탭 전환

---

## 9. 실시간 데이터 수집 (`dot_collector.py`)

| 항목 | 설명 |
|------|------|
| **통신** | BLE (Bluetooth Low Energy) via `bleak` 라이브러리 |
| **센서** | Movella DOT (spine + pelvis, 2개) |
| **데이터** | 쿼터니언 (w, x, y, z), 100Hz |
| **전송** | 1초 배치 → HTTP POST `/api/stream/push/` |
| **더미 모드** | `--dummy` 플래그로 사인파 시뮬레이션 (60Hz 기본) |

### 사용 예시
```bash
# 실제 센서 연결
python dot_collector.py --server http://192.168.1.100:8000 \
    --spine-mac AA:BB:CC:DD:EE:F1 \
    --pelvis-mac AA:BB:CC:DD:EE:F2

# 더미 모드 (테스트)
python dot_collector.py --server http://localhost:8000 --dummy
```

---

## 10. Docker 배포

### docker-compose.yml 구성

| 서비스 | 이미지 | 포트 | 역할 |
|--------|--------|------|------|
| `db` | postgres:16 | - | 데이터베이스 (볼륨 영속화) |
| `web` | 빌드(Dockerfile) | 8000:8000 | Django 개발 서버 |

### 실행 방법
```bash
docker-compose up --build
# 자동으로 migrate + runserver 실행
# http://localhost:8000 접속
```

### 환경 변수

| 변수명 | 기본값 | 설명 |
|--------|--------|------|
| `DJANGO_SECRET_KEY` | `dev-secret` | Django 시크릿 키 |
| `DJANGO_DEBUG` | `1` | 디버그 모드 (1=True) |
| `DATABASE_URL` | `sqlite:///db.sqlite3` | 데이터베이스 URL |

---

## 11. 입력 데이터 형식

### Movella DOT CSV 형식

| 컬럼명 | 타입 | 설명 |
|--------|------|------|
| `PacketCounter` | int | 패킷 순번 |
| `SampleTimeFine` | int | 시간 (마이크로초, μs) |
| `Quat_W` | float | 쿼터니언 W (스칼라) |
| `Quat_X` | float | 쿼터니언 X |
| `Quat_Y` | float | 쿼터니언 Y |
| `Quat_Z` | float | 쿼터니언 Z |
| `Acc_X/Y/Z` | float | 가속도 (m/s², 선택) |
| `Gyr_X/Y/Z` | float | 각속도 (deg/s, 선택) |

### 검증 규칙
- 파일 확장자: `.csv` (E001)
- 파일 크기: ≤ 50MB (E002)
- 최소 행 수: ≥ 100행 (E003)
- 필수 컬럼 존재 여부 (E004)
- 쿼터니언 크기 |q| ∈ [0.9, 1.1] (E005)

---

## 12. 관리 명령어

```bash
# 데모 데이터 시드
python manage.py seed_demo

# DB 마이그레이션
python manage.py migrate

# 개발 서버 실행
python manage.py runserver 0.0.0.0:8000
```

---

## 13. 주요 설계 특징

### 아키텍처
- **서비스 레이어 패턴**: 비즈니스 로직을 `services/` 디렉터리에 분리
- **이중 데이터 소스**: CSV 파일 업로드 + 실시간 BLE 스트리밍
- **이중 버퍼 설계**: Monitor 버퍼(항상 수신) + Record 버퍼(녹화 시만)
- **탭 기반 UI**: 4개 분석 모드를 단일 페이지에서 전환

### 데이터 처리
- 쿼터니언 자동 정규화 (|q| ≠ 1 시 보정)
- 두 센서 간 타임스탬프 보간 동기화
- 가우시안 스무딩 (scipy 미사용, 순수 Python)

### 임상 지표
- **PPA** (Posterior Pelvic Angle, 후방골반각)
- **LL** (Lumbar Lordosis, 요추전만)
- **SPPT-I / SPPT-E** (운동 시작/종료 변곡점)
- **ROM** (Range of Motion, 관절가동범위)
- **협응 분석** (R², Pearson 상관, 기여도 비율)

### 출력
- 실시간 Plotly.js 차트 (줌/팬/호버)
- 인쇄 최적화 (A4 가로, CSS @media print)
- 녹화 데이터 자동 저장 (`data/recordings/` CSV + JSON)
