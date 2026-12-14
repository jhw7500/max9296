# Changelog

All notable changes to the MAX9296 driver will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### 변경 — 720p(1280x720·2560x720) fps 보증 상한을 60 에서 100 으로 올린다 (#133)

- 720p 모드 표 상한 `MAX9296_HD_MAX_FPS` 를 60 에서 100 으로 올렸다. 61~100 요청은 이제 `over mode max`
  경고 없이 진행하고, 101~120 은 계속 경고 뒤 진행, 0 과 121 이상은 계속 `-EINVAL` 이다. 이 값은 요청
  정책의 경고 문턱(`max9296_fps_request_policy()`), 노출 정책의 0 검사, 디버그 로그에만 쓰이므로 ISP·
  역직렬화기 레지스터 쓰기는 바뀌지 않는다.
- 근거는 2026-12-14 .4 측정이다(`artifacts/board-20261214-issue133/`). 패키지 1.0.0.13 구성, 4채널(2560x720 두 쌍), H.265 2048kbps, 자동
  노출, 앱 추적 240초 한 번씩. 60·80·90·95·100 요청에 받은 율 59.99·79.9·89.7·94.4·98.7fps, 건너뜀
  0.03·0.14·0.30·0.68·1.27%(두 포트 중 큰 값)였고, 100 까지는 카메라 쪽이 요청한 수를 그대로 냈다.
  110·120 은 자동 노출과 수동 노출 2000us 모두 카메라 쪽이 요청의 절반 이하만 냈다. 그래서 상한을
  100 으로 정했다(100 의 손실 1.2% 를 감수한다는 사용자 결정).
- 30fps 를 넘으면 #124 의 노출 시드 상한(주기의 80%)이 걸린다. 100fps 면 8000us 다.
- 보드 확인(같은 폴더, 이 수정 모듈): 720p100 자동 노출 30분에 받은 율 98.1·98.2fps, 건너뜀 0.60·0.59%,
  `over mode max` 0건이었고, 같은 구성 기동 10번도 매번 0건이었다. 10번 중 7번은 첫 준비에서 CSI0 가
  -5 로 실패해 복구 사다리로 회복했다. 실패는 펌웨어 내려받기 전 확인에서 났고 이 수정 전 모듈에서도 보였다.
- 시험: `tests/max9296_360p_policy_test.c` 에 720p 두 모드의 표 상한과 요청 정책을 함께 묶는 전수
  시험을 더했다. 상한을 60 으로 되돌리면 61~100 이 경고가 되어 실패한다.

### 수정 — 30fps 를 넘는 모드에서도 노출 시드를 쓰고, 프레임 주기의 80% 로 자른다 (#124)

- 30fps 를 넘는 모드에서 쌍의 두 채널이(단일 모드면 그 채널이) 자동 노출이면 prepare 의 캐시 재생이 노출
  시드를 건너뛰었다. 보드에서는 자동 노출이어도 ISP 가 시드로 쓴 노출을 그대로 적용했으므로, 건너뛰면 설정
  `exp_time` 대신 펌웨어 기본 노출 10000us 가 남았다(#124 본문의 보드 읽기). #124 본문은 360p 120fps 에서 받는 fps 가
  떨어진 측정도 적었지만, 2026-12-13 같은 조건의 패키지 기본 모듈 측정은 119.86fps 였다
  (`artifacts/board-20261214-issue124/`). 그래서 이 수정으로 fps 가 나아진다고 적지 않는다.
- 이제 캐시 재생은 자동·수동 노출과 상관없이 시드를 항상 쓴다. 모드의 `exposure_safe_max_fps`(30)를 넘으면
  공유 `exp_time` 기준값을 프레임 주기의 80%(가장 가까운 정수)로 자른다 — 120fps 6667, 60fps 13333,
  50fps 16000us. 잘랐으면 `exposure seed capped` 경고를 한 줄 남긴다(채널 또는 `dual-pair`, fps, 요청값,
  적용값). 쌍 시드는 채널마다 같은 값을 다시 쓰므로 ch0 차례에서만 남긴다. 판정은
  `max9296_exposure_replay_decision()`, 상한은 `max9296_exposure_seed_cap_us()`(`max9296_exposure_policy.h`).
- 경고는 재생마다 남는다. 콜드 시작은 prepare 와 STREAMON 에서 두 번 재생한다. 30fps 를 넘는 fps 의 노출
  쓰기는 원래 값과 상관없이 `exposure write outside qualified range` 경고를 내므로, 자동 노출에서도 이제 재생마다
  이 경고가 쌍의 ch0·ch1 차례마다 한 줄씩 남는다.
- 바뀌지 않는 것: 30fps 이하(자르지 않는다), 명시적 `exp_time_chX` 재정의의 복원(자르지 않는다. dual 에서는
  재정의가 하나라도 있으면 두 채널 모두), 런타임 `exp_time`/`exp_time_chX` 쓰기의 경고 뒤 쓰기, 쌍 노출
  불변식(#64, 브로드캐스트), 따뜻한 재사용의 하드웨어 신원 등급(30fps 위/아래,
  `max9296_fingerprint_exposure_seed_capped()`). 자른 시드 값은 STREAMON 재생이 매번 현재 fps 로 다시 쓰므로
  신원이 비교하지 않는다.
- 30fps 를 넘는 수동 노출의 시드도 같은 상한으로 잘린다. 예전에는 설정값 그대로 썼다.
- 스트리밍 중 채널별 `AE On` 을 끄는 경로(`max9296_s_ctrl()` 의 `V4L2_CID_EXPOSURE_AUTO_CH0/CH1`)는 캐시된 노출을
  자르지 않고 쓴다. 30fps 를 넘는 모드에서는 다음 STREAMON 재생이 다시 자를 때까지 그 값이 남는다.
- 80% 의 근거: #124 본문의 360p 120fps 수동 노출 측정에서 주기의 48%·84% 가 같은 fps 였다. 4채널 FHD 50fps
  수동 노출 쓸기(2026-12-14, 패키지 1.0.0.13, `artifacts/board-20261214-issue124/logs/98-p13ae-m.log`)에서는
  16000·17000us(주기의 80·85%)가 10000us 대조 두 번과 같은 범위의 받은 fps(49.83~49.85)였고, 18000us 에서
  46.63·47.95fps 로 떨어졌다.
- 보드 확인(`artifacts/board-20261214-issue124/`, 이 수정 모듈): 360p 120fps 자동 노출에서 4채널 시드 6667·받은 율
  119.86fps, FHD 30fps 는 시드 10000(자르지 않음), FHD 50fps 수동 노출 18000 은 시드 16000·받은 율 49.86·49.67fps,
  720p 60fps 자동 노출(`exp_time` 10000)은 시드 10000.
- gstApp 도 고fps 자동 노출에서 `exp_time` 쓰기를 건너뛴다(gstApp #167). 두 수정을 같은 패키지 판에 싣는다.

### 수정 — `csi_rate=10` 이 단일 채널 표에도 `0x0331=0xA0` 을 써서 출력 1000 으로 시작한다 (#128)

- #126 의 리뷰 반영 커밋(a68dd48)은 `csi_rate=10` 을 `0x0331` 행이 있는 2채널 표로만 한정했다. 그래서 단일 채널
  표(`_720p_30fps_L`/`_R`, 역직렬화기마다 카메라 1대)는 출력 표 값(`0x0320=0x24`)으로 시작했고, 출력 1000 기준
  수신 설정(두 i.MX CSI 수신부 266 MHz, hs_settle 40)에서는 프레임이 하나도 들어오지 않았다.
- 이제 `csi_rate=10` 이면 단일 채널 표도 `0x0320` 을 `0x2a` 로 바꿔 쓰고, 그 바로 뒤에 `0x0331=0xA0`(bits 3:0 = 0,
  2채널 표가 받는 값과 같다)을 더 쓰며 NOTICE 를 1줄 남긴다. 이 쓰기가 실패하면 표 쓰기 실패와 같이 첫 오류로
  돌려준다. 판정은 `max9296_csi_rate_adds_timing()`, 값은 `max9296_csi_rate_added_timing()`(`max9296_csi_rate.h`).
  `csi_rate=0` 은 바뀌지 않는다.
- 근거(기준 보드, 패키지 dtb, 2026-12-13, 로그·스크립트·판정 기준은 `artifacts/board-20261213-issue128/`):
  - 이 빌드로 2채널(ch1·ch3) 1920x1080 15fps 시작 6번, 4채널 1920x1080 30fps 시작 6번이 모두 수신 오류 없이 섰고,
    매번 두 역직렬화기에서 `0x0320=0x2a`·`0x0331=0xa0` 을 되읽었다. `csi_rate=0` 이면 단일 채널 표 값 그대로였다.
  - `0x0331` 을 `0x00` 으로 둔 채 `0x0320=0x2a` 만 쓰면(#126 첫 커밋 빌드) ECC·CRC·Lost Frame Start 오류가 계속
    나고 받는 프레임이 줄었다. 흐르는 중 `0x0331=0xA0` 을 쓰면 오류가 멈췄다.
  - CPU(4코어 = 100%, 60초 두 번): 2채널 FHD15 보드 10.6%·10.4%·gstApp 1.2%, 4채널 FHD30 보드 21.6%·22.8%·gstApp 7.6%·7.4%.

### 추가 — 역직렬화기 출력 1000 을 모듈 파라미터 `csi_rate` 로 고르고, 그때 0x0331 bits 7:6 을 10 으로 쓴다 (#126)

- 새 모듈 파라미터 `csi_rate`(`int`, 기본 0, 적재 때만 읽음). `0` 이면 지금처럼 모드 표 값을 쓴다.
  `10` 이면 `max9296_load_regs()` 가 표를 쓰는 자리에서 역직렬화기 `0x0320` 을 `0x2a`(레인당 1000 Mbps)로,
  `0x0331` 의 bits 7:4 를 1010(데이터 레인 bits 7:6 = 10)으로 바꿔 쓰고 bits 3:0 은 표 값대로 둔다. 2채널 표
  (`0x0331=0xF0`)에서는 `0xA0` 이 된다. 그 밖의 값은 경고를 한 번 남기고 `0` 으로 다룬다. 매핑은
  `max9296_csi_rate.h`, 시험은 `tests/max9296_csi_rate_test.c` 다.
- 적용 범위: `0x0331` 을 쓰는 모드 표에만 적용한다. `0x0331` 행이 없는 단일 채널 표(`_720p_30fps_L`/`_R`)는
  출력 1000 과 `0x0331` 의 조합을 보드에서 잰 적이 없어, `csi_rate=10` 이어도 표 값을 그대로 쓰고 NOTICE 를
  1줄 남긴다. #128 에서 단일 채널 표에도 적용하도록 바꿨다(위 항목).
- 근거(기준 보드 .4, 두 i.MX CSI 수신부 266 MHz, ISP 펌웨어 450c, 2026-12-11, 같은 값을 넣는 시험 빌드로 잼,
  로그·스크립트·판정 기준은 `artifacts/board-20261211-issue126/`):
  - 출력 1000 에서 `0x0331` bits 7:6 = 10 으로 시작한 스트림은 32번 모두 두 포트가 수신 오류 없이 섰다.
    bits 7:6 = 11(표 값)은 12번 모두 수신 오류가 났다. bits 5:4 는 영향이 없었다.
  - 이 구성으로 4채널 1920x1080 50fps 를 600초씩 세 번 받았고 수신 오류는 0 이었다.
  - 이 PR 의 첫 커밋 빌드(`csi_rate=10` 만)로 시작 12번 모두 두 포트가 수신 오류 없이 섰고, 12번 모두 두
    역직렬화기에서 `0x0331=0xa0`·`0x0320=0x2a` 를 되읽었다(2026-12-12).
- 기본값 `0` 은 동작을 바꾸지 않는다.

### 변경 — FSYNC 펄스를 절대 시각 격자로 내고 AP1302 트리거 어긋남 한도를 0 으로 쓴다 (#120, 동작 변경)

- **이전**: FSYNC 스레드가 펄스마다 `usleep_range(high)` 와 `usleep_range(low)` 로 상대 대기를 해서,
  깨어나는 지연이 주기마다 더해져 실제 펄스율이 fps 보다 낮았다. 스레드는 일반 우선순위였다.
  AP1302 `0x6112` 는 고 fps 창에서만 0 으로 썼고 `0x6116` 은 쓰지 않았다.
- **이후**(기본값): 다음 상승 에지를 직전 예정 시각 + 주기로 잡고 `schedule_hrtimeout()` 절대 대기로
  기다린다. 상승 에지가 주기의 1/8 넘게 늦으면 그 에지부터 격자를 다시 잡아 간격이 주기의 7/8 아래로
  줄지 않게 한다(계산은 `max9296_fsync_grid.h`, 시험은 `tests/max9296_fsync_grid_test.c`). 스레드가 다시
  시작되거나(짝 장치 제거) fps 가 바뀌어도 아직 오지 않은 저장된 격자 시각보다 먼저 에지를 내지 않는다. 스레드는
  `sched_set_fifo()` 실시간 우선순위로 돈다. 펄스마다 `max9296_power_lock` 안에서 스트림 epoch 를 확인하는
  규칙(#111·#113)은 그대로다. 모든 모드의 미리보기 설정에서 `0x6112`·`0x6116` 을 0 으로 쓴다.
- 거부된 펄스 뒤에는 10ms 기다린다. 실시간 우선순위에서 바로 되돌아가면 epoch 가 지워질 때까지 CPU 하나를
  붙잡기 때문이다.
- 새 모듈 파라미터: `fsync_grid`·`trigger_no_skip`(둘 다 `bool`, 기본 1, 적재 때만 읽음),
  `fsync_spin_us`(`uint`, 기본 300, 적재 때만 정함), `fsync_pulses`·`fsync_late`·`fsync_lat_hist`(읽기 전용 카운터).
  `fsync_grid=0 trigger_no_skip=0` 이면 이전 동작이다.
- 측정(기준 보드 .4, 패키지 1.0.0.11 제품 앱, 4채널 H.265 2048kbps 자동 노출, CPU 1.6GHz 고정, 추적 240초,
  2026-12-09): 앱이 받은 프레임율(이전 방식 → 이 변경)은 640x360 60fps 59.59 → 60.00, 1280x720 60fps
  59.67 → 59.95, 1920x1080 30fps 29.86 → 29.98, 640x360 120fps 115.9 → 119.1 이다. 펄스는 모든 모드에서
  설정 fps 와 같았고 `fsync_late` 는 0 이었다. 보드·앱 CPU 는 차이가 없었다(예: 1920x1080 30fps 보드 23.5%,
  앱 7.1%, 4코어 = 100%). 같은 파일에 `fsync_grid=0 trigger_no_skip=0` 을 주면 29.86 으로 이전 값이 돌아왔다.
- 상승 에지를 격자 시각에 맞춘다: 스레드가 격자 시각보다 `fsync_spin_us`(기본 300us, 주기의 1/8 상한)만큼 일찍
  깨어 `max9296_power_lock` 밖에서 기다린 뒤 잠금을 잡고 에지를 낸다. 기다리지 않으면 에지가 타이머 깨어남
  지연만큼(.4 에서 10~100us) 늦었다. 이 변경의 빌드로 잰 값(같은 보드·조건, 2026-12-09 오후): 모든 모드에서
  에지의 97~99% 가 격자 시각 10us 안에 들었다. 녹화 채움(같은 측정 묶음의 이전 방식 → 이 변경)은 1920x1080 30fps
  노출 1ms 3.18 → 0.37%, 1280x720 60fps 0.75 → 0.06%, 640x360 60fps 0.79 → 0.04% 였고, 1280x720 30fps 0.02%,
  1920x1080 15fps 0.03%, 1920x1080 30fps 0.10% 였다. 같은 모드의 보드 CPU 는 이전 방식보다 0.4~0.8% 높았다
  (4코어 = 100%, 받는 프레임도 더 많다).
- 640x360 120fps 는 오후 측정에서 한 포트의 받은 프레임율이 단속적으로 101~110 까지 떨어졌다. 이전 방식에서도
  같은 현상이 났고, `fsync_spin_us` 0 과 300 사이에는 차이가 없었다. 오후 녹화 채움 평균은 이전 방식 5.7%(4번),
  이 변경 3.5%(6번)였다. 원인은 아직 모른다.
- 남은 차이: 하드 인터럽트 hrtimer 로 두 에지를 낸 시험 드라이버는 1920x1080 30fps 노출 1ms 에서 녹화 채움
  0.38% 였다(다른 측정 묶음). 실험 빌드에서 펄스 끝(하강)까지 99% 를 10us 안에 맞춰도 0.79~0.95% 였다.
  노출 1ms 의 건너뜀 0.1% 이하(이 변경 약 0.37%)는 #120 의 남은 항목이다.

### 변경 — 모드 fps 상한을 넘는 요청을 거부하지 않고 경고만 남긴다 (#122, 동작 변경)

- **이전**: 준비 요청·런타임 fps 변경(`s_frame_interval`)·모드 전환(`set_fmt`)·정규화·지문 검사·노출 정책이
  모드 표 `max_fps`(1920x1080 30, 1280x720 60, 640x360 120)나 전체 120 을 넘는 fps 를 `-EINVAL` 로 거부했다.
- **이후**: 하드 한계 `MAX9296_FPS_HARD_MAX` 를 AR0234 정격인 센서당 120 fps 로 두고 0 과 121 이상만
  거부한다. 모드 `max_fps` 초과는
  `printk_ratelimited(KERN_WARNING ... over mode max ...)` 를 남기고 진행한다(준비 요청은 sysfs store 에서 한 번,
  짝 장치로 전파되는 fps 는 보드 잠금을 푼 뒤 출력). 판정은 순수 헬퍼 `max9296_fps_request_policy()` 하나로 한다.
- 640x360 출력(듀얼 1280x360 포함)의 0x2020/0x6112 창을 `MAX9296_360P_MAX_FPS` 대신 하드 한계로 판정한다
  (기본 빌드에서는 둘 다 120 이라 31~120 그대로다).
- 열거(`enum_frame_interval`)도 모든 모드에서 1~120 을 광고한다. 모드 표 범위만 광고하던 첫 구현은
  기준 보드 .4 에서 4채널 FHD 31·35·360p150 이 프레임 0 이었다. gstApp 의 v4l2src 가 31 fps 를 광고하는
  2560x720 을 협상했고, `mxc_isi_cap_streamon()` 이 그 크기를 `set_fmt` 로 넣어(호출 스택으로 확인) 준비한
  3840x1080 과 하드웨어 지문이 어긋나 STREAMON 이 `-ESTALE` 로 실패했다. 열거만 넓힌 시험 모듈에서는
  FHD 31 이 수신 30.5 fps, 360p150 이 수신 74 fps 로 떴다. 광고된 상한 초과 값도 검증된 값이 아니다.
- 120 인 이유: AR0234 정격이 센서당 120 fps 다(2026-12-07 결정). 첫 구현은 레지스터·판정 한계(0x2020 8.8
  값 잘림 256, 쌍 건강 판정 상한 255000)로 254 를 두었다. 그 모듈로 .4 에서 4채널 640x360 150 fps 를
  요청하면 MAX_FPS 150 이 써졌는데도 ISP 출력은 74.4 fps 로 요청의 절반이었고, 녹화 파일은 150 fps 로
  표기됐다. 그래서 정격을 넘는 요청은 경고가 아니라 거부한다.
- 상한 초과 구간은 검증되지 않았다. FHD 30 초과는 AP1302 정수 트리거 분주로 실제 fps 가 요청보다 낮을 수 있고,
  커널 경고가 유일한 신호다.

### 수정 — AP1302 가 기동하지 않으면 콜드 초기화를 성공으로 보고하지 않는다 (#110, 동작 변경)

- **결함**: `max9296_loadfw()` 는 펌웨어를 0x3c 브로드캐스트로 두 ISP 에 함께 쓰고 I2C 쓰기가
  성공하면 끝났다. ISP별 기동 확인이 없어 한 ISP 가 부트 ROM 에 머물러도 prepare 는 `errno=0`
  이었다. 관측(이슈 #110 본문 인용, 2026-10-16, 192.168.214.6): S/W 재부팅 28회 중 18회
  AP1302 1~2개가 기동하지 않아 해당 쌍의 출력이 0 이었는데 prepare 는 성공했다.
- **새 동작**:
  - 콜드 초기화가 ISP마다 R0x2000(`PREVIEW_WIDTH`)을 세 지점에서 한 번씩 읽는다 —
    다운로드 직전(읽기 오류·0 거부), 다운로드 뒤(읽기 오류·0·ROM 값 0x0280 거부),
    프리뷰 설정 뒤(써 넣은 ISP당 폭과 다르면 거부). 뒤 두 지점은 거부될 읽기만 10 ms 간격으로
    최대 10회 다시 읽는다. 정상 ISP 는 지점마다 한 번만 읽힌다.
  - 거부되면 그 콜드 초기화가 실패한다. 응답이 없으면 읽기의 errno, 값이 틀리면 `EIO` 다.
    같은 전원 epoch 의 재시도는 기존대로 `ESTALE` 이다.
  - 결과(상태·단계·채널별 errno·값·현재 epoch 여부)를 `health_raw` 최상위 가산 필드
    `isp_boot` 로 낸다. 샘플러는 기록을 복사할 뿐 ISP 를 읽지 않는다
    (`docs/health-raw-v1.md`). 커널 로그는 거부된 ISP마다 `AP1302 boot check failed: ...`,
    통과하면 ISP마다 `AP1302 boot check passed: ...` 한 줄이다.
- **관찰 가능한 차이** (코드 기준):
  - 기동하지 않은 ISP 가 있으면 prepare(와 legacy STREAMON 의 콜드 초기화)가 실패한다.
    이전에는 성공하고 출력만 0 이었다.
  - 정상 콜드 초기화에 ISP당 I2C 읽기 3회가 더해진다. 소요 증가는 아래 실기 검증에서 약 2–3 ms 로
    추정했다.
  - `firmware=` 로 기본 폭이 640 인 펌웨어를 쓰면 매번 다운로드 뒤 단계에서 실패한다.
- **검증**: 호스트 테스트 `tests/max9296_isp_boot_test.py`(단계별 판정, 재읽기 예산, 두 ISP
  모두 판정, 단일 모드 주소, 다운로드 전후 배치와 `health_raw` 무읽기 계약)와
  `tests/max9296_cold_init_epoch_test.py`(기록을 지우는 시점, 설정 후 실패 전파).
- **실기 검증 (2026-10-18, pim-camera-v016 192.168.214.4, single mode 1920x1080@15)**: 새 모듈로
  S/W 재부팅 10회에서 거짓 실패 0, 매 부팅 두 인스턴스 모두 통과 줄과 `isp_boot` `OK` 가 있었다.
  `end_fw_load` → `loaded` 구간 중앙값은 원본 106.8 ms, 새 모듈 107.6 ms(각 n=20)로, 콜드 초기화당
  읽기 세 번의 증가는 약 2–3 ms 로 추정한다. 측정 방법·판정·양성 대조·부팅별 로그는
  `artifacts/board-20261018-issue110/README.md`.
- **실기 검증 (2026-10-19, 문제 카메라 보드 192.168.214.6, dual-wide 2560x720@15)**: 패키지 원본
  모듈과 새 모듈로 각각 S/W 재부팅 15회. 가동 75 s 에 사용자 공간에서 읽은 R0x2000 을 정답으로 썼다.
  원본은 판정할 수 있었던 13회 중 11회에서 ISP 1~2개(1-0048 0x11 = 0x0280 10회, 2-0048 0x12 =
  0x0000 2회, base-5 는 둘 다)가 기동하지 않았는데 prepare 는 `errno=0` 이었다. 새 모듈은 15회 중 6회에서 같은 두 ISP 의 실패를
  잡았다 — 다운로드 뒤 0x0280 7회, 다운로드 전 0x0000 3회, 모두 `errno -5`. 시도마다 커널 로그와
  prepare errno 가 맞았고, 실패로 끝난 인스턴스의 `isp_boot` 는 같은 채널·단계였다. 75 s 정답이
  있었던 11회는 ISP 22개가 모두 기동해 있었고(침묵 실패 0 — 원본은 같은 계측으로 13회 중 11회), dual 의 설정 후
  단계는 ISP 4개 모두 0x0500 으로 통과했다. 놓침과 거짓 실패는 시험할 표본이 없었다 — 그 11회에는 정답상
  실패한 ISP 도, 마지막 시도가 실패한 인스턴스도 없었다. 실패로 끝난 인스턴스 4개는 모두 75 s 정답이 없는
  부팅에 있었고, 실패 줄 10건은 드라이버 자신의 읽기일 뿐 독립 정답과 대조되지 않았다(회복한 2회의 정답은
  재시도를 반영한다). 다운로드
  뒤 실패 비율은 원본 10/13, 새 모듈 첫 시도 4/15 로 달랐지만 모듈 판과 계측이 달라 원인은 가리지
  못했다. 설정 후 단계의 실패는 실기에서 나오지 않았다. `artifacts/board-20261019-issue110-dual/README.md`.

### 수정 — 정지한 스트림의 FSYNC 상태가 RUNNING 으로 되살아나지 않고, 1-0048 이 멈춰도 2-0048 이 FSYNC 를 받는다 (#111, 동작 변경)

- **결함 A**: `max9296_fsync()` 는 펄스를 낸 뒤 `max9296_power_lock` 을 풀고 low 구간
  (15 fps 에서 65,666 µs)을 잔 다음, 잠금 없이 `state.fsync = RUNNING` 을 썼다. 그 사이
  STREAMOFF 가 쓴 IDLE 이 덮여 정지한 스트림이 RUNNING 으로 남았고, 다음 STREAMON 의
  enable 워커는 그 스트림의 첫 FSYNC 펄스보다 먼저 CSI 출력(0x0313)을 켰다.
  실측(2026-10-16, pim-camera-v016 192.168.214.4, 계측 빌드): 정지 7회 모두에서 정지한
  인스턴스에 대한 RUNNING 대입 14건.
- **결함 B**: FSYNC 스레드는 GPIO 소유자(1-0048)의 `restart` 만 보고 펄스를 보류했고,
  그 값은 소유자 자신의 STREAMON 에서만 풀렸다. 그래서 1-0048 이 멈춘 뒤 2-0048 단독
  STREAMON 은 FSYNC 를 받지 못해 출력이 켜지지 않았다(같은 날 실측: `v4l2-ctl` 단독
  20 초 동안 0x0313 미실행). 코드상으로는 2-0048 이 스트리밍 중일 때 1-0048 이 멈춰도
  2-0048 의 펄스가 끊긴다(미실측).
- **새 동작**:
  - RUNNING 은 `max9296_fsync_pulse_current()` 안에서, 펄스를 허가한 스트림에 대해서만
    power lock 을 쥔 채 기록한다. STREAMOFF·remove 의 IDLE 기록도 같은 잠금 아래이므로
    정지한 스트림이 RUNNING 으로 돌아오지 않는다.
  - STREAMOFF 는 자기 `state.fsync` 만 IDLE 로 만든다. 상대가 아직 스트리밍 중이면 그
    상태와 펄스는 그대로다.
  - `restart` 보류(필드, 300 ms 폴링, 해제 뒤 1 s 대기)를 없앴다. 펄스는 전과 같이 현재
    epoch 로 commit 된 스트림에만 나간다.
- **관찰 가능한 차이** (코드 기준):
  - 다시 시작한 스트림은 IDLE 에서 출발해 첫 펄스 전 워밍업 1 s 를 거친다(두 쪽이
    함께 시작하면 dual 분기에서 최대 2 s). 이전에는 결함 A 로 RUNNING 이 남아 워밍업을
    건너뛰는 일이 잦았고, 1-0048 이 다시 시작할 때는 그 대신 보류(0~0.3 s + 1 s)가
    걸렸다.
  - 1-0048 이 멈춰 있어도 2-0048 이 스트리밍하면 공유 FSYNC 넷(GPIO1_IO05)에 펄스가
    나가므로 1-0048 쪽 카메라도 그 펄스를 받는다.
  - 한쪽이 스트리밍 중일 때 다른 쪽이 다시 시작하면 dual 분기 워밍업 동안(약 1 s)
    스트리밍 중인 쪽 펄스가 멈춘다. 부팅 때 두 쪽이 차례로 시작할 때 이미 있던 동작이다.
- **실기 검증 (2026-10-17, pim-camera-v016 192.168.214.4)**: 이 변경에 상태 전환 로그만 더한
  계측 빌드(srcversion `D8CFC4AB`)로 쟀고, 측정 뒤 원본으로 원복했다. 판정에 쓴 로그
  분석기는 수정 전 코드의 같은 계측 로그(2026-10-16)에서 결함 A 를 검출하는 것을 먼저
  확인했다. 측정 명령·판정 규칙·양성 대조·집계는 `artifacts/board-20261017-issue111/README.md`,
  판정에 쓴 줄만 걸러 낸 저널과 측정 출력은 같은 디렉터리의 `logs/`, 걸러 내기 전 원시 로그는
  `raw/`(미공개)에 있다.

  | 항목 | 결과 |
  |---|---|
  | v4l2-ctl 두 노드 정지 순서 2종 × 10 | 정지한 인스턴스 RUNNING 전환 0, 정지·시작 반환 시 `state.fsync` RUNNING 0 |
  | 시작마다 첫 FSYNC 펄스와 0x0313 순서 | 위반 0 (commit 뒤 첫 펄스 1.00~1.51 s, 0x0313 1.33~1.86 s) |
  | 1-0048 정지 뒤 2-0048 단독 90 프레임 | 5/5 (깨끗한 부팅마다 1회) |
  | gstApp·ord·vcm 정상 종료 / 강제 종료 후 재기동 | 10/10 / 10/10, NO DATA 0 |
  | 부팅 | 10/10 |
  | 2-0048 정지 상태의 1-0048 단독 | 3/3 (55 프레임, 14.95~14.96 fps) |
  | 1-0048 정지 중 공유 FSYNC 펄스를 받은 뒤 | 1-0048 디시리얼라이저·ISP·링크 OK, 시작·재시작 4회 각 55 프레임 — 이상 없음 |
  | 한쪽 스트리밍 중 다른 쪽 정지 / 재합류 (양방향 각 3회) | 스트리밍 쪽 CSI 수신 최대 공백 0.14 s / 1.01~1.08 s (dual 워밍업) |

  같은 부팅에서 v4l2-ctl 단독 시험을 반복하면 2-0048 의 CSI 수신 IRQ 가 0 이 되는 현상이
  따로 나왔다. 그동안 max9296 의 출력 활성화·펄스와 AP1302 프레임 진행은 정상이었고,
  수정 전 코드에서도 CSI0 쪽에서 같은 모양이 나왔다(원인 미규명). gstApp 운용 경로와
  재부팅 뒤에는 나오지 않았다.

### 변경 — `crop_enable=false` 가 줌 레지스터를 기본값으로 되쓴다 (동작 변경)

- **이전 동작**: `crop_enable` 이 false 면 `max9296_apply_cached_crop()` 이 조기
  return 해 AP1302 `0x1010`/`0x1012`/`0x118c`/`0x118e` 를 **전혀 건드리지 않았다.**
  "false = host write 생략" 이 2.9 에서 정한 원칙이었다.
- **문제**: 되돌릴 주체가 없어 런타임에 올린 줌이 살아남는다. `dz=125` 를 건 뒤
  `crop_enable=0` + `dz=100` 으로 내리고 gstApp 을 재기동해도 `0x1010` 이 `0x0140`
  으로 남고, 그 상태에서 V4L2 는 `crop_enable: 0 / dz: 100` 을 보고한다. 다른
  컨트롤은 캐시에서 재적용되는데 줌만 예외라 설정값과 하드웨어가 갈린다.
  보드 하드 리셋(`cam_hard_reset.sh`)과 서비스 재시작으로도 지워지지 않았다
  (2026-09-21 pim-camera-v016 실측).
- **새 동작**: false 여도 줌 튜플을 쓴다. 단 사용자 캐시가 아니라 **모드 테이블에
  선언된 해상도별 기본값**을 쓴다. `ctrl_cache` 는 손대지 않으므로 다시 true 로
  올리면 사용자 값이 그대로 복원된다.
- **기본값 선언 위치**: `struct max9296_mode_info` 에 `default_dz` /
  `default_dz_x` / `default_dz_y` 를 추가하고 10개 모드 엔트리 전부에 넣었다.
  **현재 값은 전 모드 동일** — `MAX9296_DZ_DEFAULT`(100 = 1.00배)와
  `MAX9296_DZ_CENTER_DEFAULT`(0x8000 = 중앙). 해상도별로 따로 둔 이유는 벤더
  펌웨어가 실제로 720p 에만 1.25배를 넣었던 전례(`c555c59`)가 있어서, 다시 갈릴 때
  적용 경로를 건드리지 않고 테이블만 고치면 되게 하려는 것이다.
- **화각 영향 없음**: 기본값이 1.00배이므로 크롭을 쓰지 않는 운영 구성에서 보이는
  그림은 그대로다. 달라지는 것은 크롭을 켰다 끈 뒤의 복구뿐이다.
- 관찰 가능한 차이: `crop_enable=0` 에서도 채널당 i2c write 4회가 발생하고
  커널 로그에 `crop apply enable=0 ...` 이 남는다(이전에는 로그도 없었다).
- **실기 A/B 검증 (2026-09-21, pim-camera-v016 192.168.214.4)**: 같은 보드에서 모듈만
  바꿔 같은 스크립트를 돌렸다. `crop_enable` 은 전 구간 0 으로 고정해 fingerprint 를
  바꾸지 않았고(리셋·펌웨어 재적재 없음 — dmesg firmware 언급 0줄), `0x1010` 을
  out-of-band i2c 로 `0x0140` 주입한 뒤 warm 재진입시켰다.

  | 모듈 | srcversion | warm 재진입 후 `0x1010` | `0x00d8` | `crop apply` 로그 |
  |---|---|---|---|---|
  | HEAD `b17e7c2` | `26C05C5B…` | **`0x0140` 유지** | 14.8000 us | 없음 (건너뜀) |
  | 변경 적용 | `55DAE1C4…` | **`0x0100` 복귀** | 11.8667 us | `crop apply enable=0 … dz=100` |

  두 경우 모두 V4L2 는 `crop_enable: 0 / dz: 100` 을 보고했다 — 즉 HEAD 에서는 보고값과
  하드웨어가 갈렸고 변경 후에는 일치한다. 크롭 ON 경로도 같이 확인했다: `dz=125` 에서
  `0x0140` / 14.8000 us 로 정상 적용되고 되돌리면 `0x0100` / 11.8667 us 로 복귀한다.
  위 조건은 chip 재초기화가 없음을 확인한 상태에서 쟀다 — 같은 창에서 probe(`shared Init`)
  0건, 펌웨어 재적재(`loaded v4l-ap1302-…`) 0건, `max9296_reset` 0건.
- **왜 기존 동작이 우연에 기대는가**: 앱 재기동 뒤 `0x1010` 이 깨끗해 보이는 경우가 있는데
  그것은 드라이버가 되돌려서가 아니라 **복구 계획이 `camera_hard_reset` 으로 승격**돼
  디바이스 rebind → probe → `max9296_reset` → AP1302 펌웨어 재적재를 거치기 때문이다
  (`cam_operate_control` 로그 `plan: action=camera_hard_reset reason=dirty=true`). 승격은
  직전 실행이 상태를 dirty 로 남겼을 때만 일어나므로 **보장되지 않는다.** 승격 없이
  gstApp 만 다시 뜨면(`cam_action_gstapp_restart` 는 `rmmod`/`modprobe`/`unbind` 를 하지
  않는다) 이전 줌이 그대로 남는다. 이 변경은 그 우연을 제거해 드라이버가 스스로 기본값을
  보장하게 한다.
- **실기 검증 완결 (2026-09-22)**: 앞서 미실측으로 남긴 두 항목을 보드에서 직접 쟀다.
  - **펌웨어 power-on 기본값을 측정했다.** 구 모듈(`crop apply enable=1` 포맷만 보유,
    `crop apply` 로그 0건 = 드라이버 미개입)로 하드 리셋 후 읽은 값이 ch0/ch1 모두
    `0x1010=0x0100` · `0x1012=0x8000` · `0x118c=0x0080` · `0x118e=0x0080` 이다.
    **드라이버가 쓰는 네 값과 정확히 일치**하므로, 크롭을 쓰지 않는 운영 구성에서 이
    변경은 레지스터 값을 하나도 바꾸지 않는다.
  - **single 토폴로지를 실기 확인했다.** `enable=1`(좌)·`enable=2`(우) 각각에서
    `0x1010=0x0140` · `0x118c=0x0040` · `0x118e=0x00c0` 을 out-of-band 주입한 뒤 warm
    재진입시키면 셋 다 기본값으로 복귀한다(라인타임 14.8000 → 11.8667 us). 같은 창에서
    probe 0건 · 펌웨어 재적재 0건 · `max9296_reset` 0건이므로 복귀는 드라이버가 한 것이다.
    `enable=2` 는 `zoom apply channel=ch1`, `enable=1` 은 `ch0` 으로 갈린다 — 우측 경로의
    시드가 하드웨어에 도달하는 것까지 확인됐다. 중심 좌표를 비대칭으로 주입했는데도
    둘 다 정정되므로 factor 만 되돌리는 것이 아니다.
- **남은 범위 한계**: A/B 대조 자체는 dual 2560x720 에서 쟀다. single 은 위 복원 동작만
  확인했고 구 모듈과의 대조 실험은 하지 않았다.
- **리뷰 반영 (tribunal 라운드 1, MEDIUM 1 + LOW 1)**:
  - 시드를 `sensor->current_mode` 가 아니라 `max9296_resolve_prepare_mode_locked()`
    에서 받는다. 우측 단일채널 테이블(`_R`)은 좌측과 **공개 모드 id 를 공유**하고
    `current_mode` 로 발행되기 전에 좌측 쌍둥이로 정규화되므로, `current_mode` 를
    읽으면 single-right(`enable==0x02`)에서 **좌측 시드가 조용히 적용**되고 `_R`
    엔트리의 시드는 영원히 도달 불가였다. 오늘은 열 엔트리 값이 같아 오동작이
    없지만, 값을 분기시키는 순간 효과도 진단도 없이 무시되는 함정이었다.
  - 모드 테이블 검사를 토큰 개수에서 **엔트리별 구조 검사**로 바꿨다. 기존 검사는
    `MAX9296_DZ_DEFAULT` 출현 횟수를 세어, 한 모드의 시드를 분기시키면 실패했다 —
    필드를 둔 목적(테이블만 고치는 분기)을 테스트가 스스로 막고 있었다. 이제 각
    엔트리가 세 값을 선언하고 값이 ABI 범위 안이면 통과하며, 빠지면 실패한다.
  - harness 에 **우측 시드 반영 케이스**를 추가했다(+8 checks). 해석기가 좌측과 다른
    `_R` 테이블을 돌려줄 때 하드웨어가 그 값을 받는지 본다. 수정을 되돌리면 실패한다.
- **리뷰 반영 2차 (tribunal 새 라운드 1, MEDIUM 1 + LOW 2 + refuted 1)**:
  - **문서 여섯 곳의 `crop_enable=false → 쓰기 없음` 규범을 정정했다.** `RELEASE_NOTES.md`
    (같은 미릴리스 창에서 "원칙 유지" 라고 선언하고 있었다), `V4L2_CTRL_GUIDE.md`(3곳),
    `docs/parallel-prepare-v1.md`, `docs/360p-readout-120fps-validation.md`,
    `docs/exposure-limits.md`(§2.3 본문과 §4.3 운영 복구 절차). 특히 운영 런북은
    수동 `i2cwrite 0x1010 0x0100` 을 유일한 복구로 안내하고 있어, 그대로 두면 현재
    드라이버에서 운영자가 틀린 상태를 예상하게 된다. 구버전 보드용 절차로 범위를 좁혔다.
  - 시드 출처를 **published 하드웨어 신원 우선**으로 바꿨다. `resolve_prepare_mode_locked()`
    는 요청값 `sensor->enable` 을 보는데 sysfs 로 재프로그램 없이 움직일 수 있고, 주소는
    프로그램된 `last_mode` 에서 온다. 다른 write 경로가 모두 쓰는 게이트가 crop 에만
    없어, 없앤 silent-wrong-seed 가 다른 입력으로 재진입했다. 이제
    `hardware_valid` 면 `initialized_fingerprint.mode`, 아니면(cold prepare) resolver 다.
  - 시드에 **ABI 범위 검증**을 붙였다. 사용자 튜플은 `preflight_prepare_locked` 가
    범위 밖이면 `-EINVAL` 인데, 시드는 그 경로를 타지 않아 truncate 된 채 기록될 수
    있었다. 범위 밖이면 기본값으로 떨어지고 경고를 남긴다.
  - CHANGELOG 의 "구 코드에서 10건 실패" 를 **19건**으로 정정했다(리뷰어가 반증).
- 테스트: `tests/max9296_360p_zoom_exposure_test.py` 의 "disabled crop is not gated
  before every AP1302 write" 계약을 새 계약으로 교체했고,
  `tests/max9296_exposure_failure_test.py` 에 `crop_enable=false` 가 실제로 기본값을
  내려쓰는지 컴파일해서 확인하는 케이스를 3개 토폴로지(single-left/single-right/dual)에
  추가했다(357 → 395 checks). 구 코드에 새 테스트를 걸면 19건이 실패한다.

### 기록 정정 — 2.9 의 720p 화각 변경 (2026-09-21 확인, 동작 변경 없음)

- **2.9 이전에는 720p 모드에 1.25배 디지털 줌이 하드코딩돼 있었다.** 최초 벤더 소스
  (`c555c59`, 2026-02-03)부터 `max9296_s_stream` 이 모드 id 에 따라 갈라 720p
  (`2560x720`, `1280x720`)에는 `0x1010 = 0x0140`(1.25x)을, 1080p(`3840x1080`,
  `1920x1080`)에는 `0x0100`(1.00x)을 썼다. 코드에 주석이 없어 의도는 알 수 없다.
- `7c0d782` 가 그 하드코딩을 제거하고 `1108e57` 이 `crop_enable`(기본 false) 뒤로
  게이팅했다(둘 다 2.9, 2026-08-28). **`crop_enable=false` 에서 `0x1010` 등을 건드리지
  않는 것은 당시 정한 원칙이며 그대로 유지한다.** 2.9 항목에 이미 그렇게 적혀 있다.
- **결과적으로 2.9 부터 720p 화각이 넓어졌다.** 센서 판독 window 가 1536x864 에서
  1920x1080 으로 돌아왔다. 2.9 항목은 `dz` 기본값을 "AP1302 기본값과 같은 100"으로
  바꿨다고만 적어, 드라이버가 그전까지 720p 에 1.25 를 *쓰고 있었다*는 점과 그래서
  화각이 바뀐다는 점이 드러나지 않는다. 이 항목이 그 공백을 메운다.
- 부수 효과: 720p 라인타임 14.80 → **11.867 us**, 노출 하한 29.6 → **23.7 us**
  (하한 = `COARSE_INTEGRATION_TIME` 2행 x 라인타임).

### 2.12 근거 수치 정정

- 2.12 의 "AP1302 펌웨어의 720p 라인타임은 14.80 us" 는 **1.25배 크롭이 걸린 상태의
  값**이다. 크롭이 없는 2.9 이후 기본 상태에서는 `LINE_LENGTH_PCK` 1068 / 90 MHz =
  **11.867 us** 다. 실측이 14.80 보다 **빠르므로 HD 60 FPS 상한 근거는 그대로
  유지되며 여유가 오히려 늘어난다**(11.867 x 1080 = 12.8 ms → 약 78 FPS).
- 2.12 본문은 당시 기록이므로 고치지 않았다. 이 항목이 정정본이다.
- `max9296_360p_policy.h` 머리 주석도 같은 14.80 us 를 인용하고 있었다. **같이 고쳤다** —
  주석 외 변경은 0줄이고 `#define` 값은 전부 그대로다(`MAX9296_HD_MAX_FPS 60U` 포함).
  실측 11.867 us 가 14.80 보다 빨라 60 FPS 상한 근거는 유지되며 여유가 늘어난다.

### 근거 (2026-09-21, pim-camera-v016 2대)

- 드라이버 2.3(`srcversion 845F7EA4C90CE299B97F361`) 보드와 현재 드라이버 보드를
  같은 1280x720 에서 비교했다. AP1302 펌웨어는 동일하다(md5 `c0830fa0…`, 81,616 B).

  | | 현재 드라이버 | 2.3 |
  |---|---|---|
  | `0x1010` DZ_TGT | `0x0100` (1.00x) | `0x0140` (**1.25x**) |
  | 센서 window | 1920x1080 | 1536x864 |
  | `LINE_LENGTH_PCK` | `0x042c` (1068) | `0x0534` (1332) |
  | 센서 판독 시간 | 12,816 us | 12,787 us |

- 현재 드라이버에서 `crop_enable=1, dz=125` 를 걸면 `0x300C`·`X/Y_ADDR`·판독 시간이
  2.3 과 레지스터 단위로 일치한다. `crop_enable=1, dz=100` 은 변화가 없다 — 플래그가
  아니라 배율이 변수다.
- 기전: ISP 출력 라인 레이트가 고정(약 56.2 klines/s)이고 입력 라인 레이트 = 출력 x
  세로 축소비다. 줌으로 판독 행이 1080 → 864 로 줄면 축소비가 1.5 → 1.2 가 되어 같은
  출력 속도를 맞추려 행당 시간이 길어진다. 출력 해상도(1280x720)는 바뀌지 않는다.
- 상세: `docs/exposure-limits.md` §2.3, `docs/fps-limit-analysis.md` §3.4.

## [2.12] - 2026-09-04

### Changed
- 드라이버 버전을 2.11에서 2.12로 올렸다.
- 1280x720과 2560x720의 일반 FPS 협상 상한을 30에서 60으로 올렸다
  (`MAX9296_HD_MAX_FPS`, `max9296_360p_policy.h`). `docs/fps-limit-analysis.md`가
  1280x720 @60 요청에서 54.0~55.5 FPS를 펌웨어·드라이버·DTS 변경 없이 실측했고,
  AP1302 펌웨어의 720p 라인타임이 14.80 us(60 FPS급)이므로 기존 30은 하드웨어가
  아니라 드라이버가 만든 상한이었다. init/single/dual/right-hand 네 개 720p 모드
  테이블이 모두 이 상수를 공유한다.
- 1920x1080과 3840x1080은 30을 유지한다. 1080p 모드의 라인타임 26.27 us로는 60 FPS
  트리거 주기 안에 한 프레임을 못 읽어 AP1302가 정수 트리거 분주로 떨어지고, 요청을
  올릴수록 오히려 나빠진다(40 -> 19.9, 60 -> 19.8 FPS). 이를 여는 것은 드라이버 상수의
  문제가 아니다 — 센서 라인타임과 ISP 클럭 트리가 함께 정합된 벤더 펌웨어가 필요하다.
  blob의 `HINF_MIPI_FREQ`만 올리면 동반 PLL·분주비가 맞지 않아 ISP 출력이 0이 된다
  (`docs/fps-limit-analysis.md` §1, §4.3, §7).
- `EXP_TIME(0x500c)` 쓰기 안전 상한은 모든 모드에서 30 FPS 그대로다. 따라서 1280x720의
  31~60 FPS도 640x360의 31~120 FPS와 같이 경고 후 적용 구간이 된다.

### Unchanged
- 640x360 고속 preview 경로는 출력 해상도 640x360으로 계속 게이트된다. HD 상한을
  올려도 이 경로로 들어가지 않으며, 테스트가 이를 어서션으로 고정한다.

### 보드 검증 (2026-09-04, pim-camera-v016)

드라이버 2.12를 적재해 실측했다. **상한 해제는 확인됐고, 전달률은 측정하지
못했다.**

- 모드별 FPS 상한 11케이스가 전부 설계대로였다. 1280x720/2560x720은 60 ACCEPT
  61 REJECT(`max9296_s_frame_interval ... fps=61 max_fps=60 rejected`),
  1920x1080/3840x1080은 30 ACCEPT 31 REJECT, 640x360은 120 ACCEPT 121 REJECT다.
  2.11에서 `-EINVAL`이던 HD 60 요청이 통과한다.

### 범위 — 드라이버 협상 상한만 해제한다

`max_fps`는 드라이버가 허용하는 **요청 상한**이며, 그 FPS가 실제로 전달된다는
보장도 상위 스택이 그 조합을 지원한다는 보장도 아니다. 640x360의 120이 요청
상한이지 전달 보장이 아닌 것과 같은 성격이다.

HD 60의 실제 전달률은 이번에 측정하지 못했다. 측정 계기(`cam_fps_stack.sh`)
자체는 운영 640x360@30 스트림에서 센서 30.0 / ISP 29.9 / CSI2 29.7 / ISI 29.9,
계층별 손실 1% 이하로 검증했다.

## [2.11] - 2026-09-01

### Changed
- 모드가 허용하는 FPS 범위에서는 `EXP_TIME(0x500c)` 수동 쓰기를 더 이상
  30 FPS 기준으로 차단하지 않는다. 31~120 FPS에서는 채널, 모드, FPS,
  요청 노출값, frame period와 기존 검증 상한을 경고로 남긴 뒤 I2C 쓰기를
  진행한다.
- 640x360@120에서 JSON 초기 수동 노출과 런타임 `exp_time`/`exp_time_chN`
  변경을 모두 허용한다. AE auto의 고속 초기 exposure seed 생략 동작은 유지한다.
- 모드 상한을 넘는 FPS, 0 FPS 또는 잘못된 검증 상한은 계속 `-EINVAL`로
  거부한다. SoC 정지 이력이 있는 수동 WB `0x510a`는 추가하지 않았다.
- 드라이버 버전을 2.10에서 2.11로 올렸다.

### Operational note
- 120 FPS의 nominal frame period는 약 8,333 us다. `exp_time=5000`처럼
  10,000 us보다 작은 값도 설정할 수 있으며, frame period 이상 값도 시험을
  막지는 않지만 `over_period=1` 경고가 남는다. 실제 영상과 전달 FPS는 보드에서
  함께 확인해야 한다.

## [2.10] - 2026-08-31

### Changed
- AR0234의 120 FPS 사양보다 낮은 compile-time 협상 제한을 두지 않도록 일반
  640x360 `MAX9296_360P_MAX_FPS` 기본값을 30에서 120으로 올렸다. 별도
  qualification 플래그 없이 single 640x360과 dual 1280x360에서 1~120 FPS를
  요청할 수 있다.
- HD/FHD의 일반 상한은 30 FPS로 유지한다. 배포 edgeconf의 초기 선택값도
  640x360@30을 유지하며, 120 FPS가 필요할 때 `.VHL_CAM.fps=120`으로 선택한다.
- 드라이버 버전을 2.9에서 2.10으로 올렸다.

### Safety
- 모든 모드의 `EXP_TIME(0x500c)` 쓰기 안전 상한은 30 FPS로 유지한다.
  640x360의 31~120 FPS에서는 AE auto가 exposure seed를 생략하고, 수동 노출 및
  manual AE 전환은 I2C 전에 `-EBUSY`로 거부한다.
- 120은 요청 허용 상한이며 실제 전달 FPS 보장은 아니다. 기존 KEEP/FHD-readout
  실측 113~115 FPS와 엄격 118.8 FPS 미달 결과를 그대로 공개한다.

## [2.9] - 2026-08-28

### Fixed
- 듀얼 합성 모드에서 서로 다른 채널별 디지털 줌 배율이 AP1302 센서 판독 높이를
  다르게 만들 수 있는 위험을 공통 배율 ABI로 구조적으로 차단했다.
- 녹색 화면은 센서/ISP 손상이 아니라 `1280x360 RGBP` raw를 UYVY로 해석한
  consumer format mismatch임을 raw RGB565 및 RTSP decode로 확인했다.
- 후보 빌더를 tracked working-tree의 임시 snapshot에서 실행해 연구용 120 FPS
  module/object가 양산용 generic build 경로에 남거나 기존 후보 artifact를 다음
  `make clean`이 삭제하지 않게 했다.
- 엄격 120 FPS 판정은 유효한 sensor/AP HINF 표본 전부와 CSI/ISI가 각각
  118.8 FPS 이상일 때만 통과하며, AP 읽기 실패를 0 FPS 평균이나 합격으로
  처리하지 않는다.

### Added
- single 640x360과 dual 1280x360(채널당 640x360)의 AP1302 preview context를
  width/height/full-ROI/aspect 단위로 원자 적용한다. 기본 `KEEP`은 AP1302/CSI
  출력만 바꾸며 AR0234 sensor readout 변경을 주장하지 않는다.
- `crop_enable` boolean V4L2 제어(기본 false)와 prepare fingerprint를 추가했다.
  false에서는 `0x1010`, `0x1012`, `0x118c`, `0x118e` 쓰기가 0회이고 true에서는
  공통 배율·채널별 중심 전체 tuple을 factor-last 순서로 적용한다.
- 640x360 sensor-mode `KEEP`, 0~15 후보를 같은 revision에서 격리 빌드하는 도구와
  AP1302/AR0234 readback, 엄격한 120 FPS, CPU/RSS/DDR/온도, raw UYVY 녹색·stride
  측정 게이트를 추가했다.

### Changed
- 디지털 줌 배율은 공통 `dz`만 노출하고 기본값을 AP1302 기본값과 같은
  `100`(1.00x)으로 변경했다. 채널별 `dz_chX` 컨트롤과 캐시는 제거했다.
- 조준 자유도는 채널별 `dz_x_chX`/`dz_y_chX`로 유지한다. 펌웨어 재로드와
  스트림 재시작 때도 공통 배율과 채널별 중심을 복원한다.
- 1920x1080/1280x720/640x360 production 일반 상한과 모든 모드의 노출 쓰기
  안전 상한을 30 FPS로 유지한다. 후보 조사용 build만
  `MAX9296_360P_MAX_FPS=120`을 명시한다. qualification build의 high-FPS AE auto는
  exposure seed만 생략하고, 수동 노출은 첫 mode I2C 전에 거부한다.
- streaming 중 `crop_enable` 변경은 `-EBUSY`; 배율·중심 tuple은 runtime 변경
  가능하다. 동일 enable 값의 no-op은 성공하고 실제 전환만 `-EBUSY`다.
  true→false의 기존 hardware crop 제거에는 hard reset/firmware reload가 필요하며
  gstApp 재시작만으로는 충분하지 않다.
- 드라이버 버전 2.8 -> 2.9.

### 검증
- health exporter 22건, probe cleanup, parallel prepare, 360p/노출/공통 줌,
  후보 빌드 17건, FPS/readback, resource capability, UYVY 무결성 테스트 통과.
- KEEP 640x360에 120 FPS를 요청한 보드 실측은 AP/CSI/ISI 약 113~115 FPS로
  엄격 기준 118.8 FPS를 통과하지 못했다. sensor-mode 0~15를 두 번씩 hard reset해
  확인했으나 검증 가능한 full-FOV 640x360 전용 readout profile은 없었다.
- i.MX8 BSP 5.10.35 크로스 빌드 성공(`max9296.ko`, srcversion
  `DA89ABE8A6E147911293CE6`, SHA-256
  `b27ae021fe4cb569ed6264712fabebb2a6b2cb6f5ab27278aebdb4113e09fc33`).

## [2.8] - 2026-08-27

### Added
- `1280x360` 듀얼(채널당 640x360)과 `640x360` 싱글 left/right 모드를 V4L2
  format 및 parallel prepare ABI에 추가.
- 공유 `dz`/`dz_x`/`dz_y`와 채널별 `*_chX` 디지털 줌 컨트롤. 줌 배율은
  100~300%를 AP1302 8.8 fixed-point로 변환하고, 중심 좌표는 0~65535 정규화 ABI를
  `DZ_CENTER_X/Y(0x118c/0x118e)`로 변환한다. 캐시는 펌웨어 재로드 뒤 복원된다.

### Safety
- 모드의 일반 `max_fps`와 별도로 `exposure_safe_max_fps=30` 정책을 추가했다.
  31~120 FPS의 `EXP_TIME(0x500c)` 쓰기는 I2C 전에 `-EBUSY`로 거부하고 채널,
  모드, FPS, 요청 노출값, 안전 상한을 로그에 남긴다.
- 모든 `0x500c` 쓰기를 단일 guarded helper로 통합했으며, SoC 정지 이력이 있는
  수동 WB `0x510a` 쓰기는 추가하지 않았다.
- `0x1012`는 중심 X가 아니라 줌 전이 속도임을 레지스터 문서와 보드에서 확인해
  즉시 적용값 `0x8000`만 사용한다. 중심 조준은 `0x118c/0x118e`를 사용한다.

### Changed
- 드라이버 버전 2.7 -> 2.8.
- live control I2C 주소는 요청 중인 `current_mode`가 아니라 실제 프로그램된
  `last_mode` 토폴로지를 기준으로 선택한다. pending S_FMT 값은 캐시만 하고 성공한
  STREAMON 이후 하드웨어 쓰기를 재개한다.

### 검증
- 호스트 계약/회귀 테스트: health exporter 22건, probe cleanup, parallel prepare,
  360p/노출/줌 테스트 통과.
- i.MX8 BSP 5.10.35 크로스 빌드 성공(`max9296.ko`).
- AP1302 레지스터 사전 보드 측정: 채널별 `0x118c/0x118e` 이동 독립성 및
  `0x1012` step 동작 확인.

## [2.7] - 2026-08-21

### Changed
- `ctrl_cache.pending` 제거 (#28, #29). 2.6 이 고친 것은 증상이고, 원인은 이
  플래그가 dirty 표시와 실행 게이트 두 뜻을 겸한 것이었다.

  독자는 `max9296_apply_cached_controls()` 의 가드 하나뿐인데, 두 호출부
  (`max9296_stream_commit_locked()`, `max9296_enable()`)가 **모두** 부르기 직전에
  `pending = true` 로 세워 그 가드를 무력화하고 있었다. 게이트는 아무 역할도 하지
  않으면서 "누가 먼저 소모했는가"로 동작을 가르는 함정만 남긴 셈이다 (#26).

  캐시가 비어 있는데 apply 가 불릴 창은 존재하지 않는다 - probe 는 5749 행
  `v4l2_ctrl_handler_setup()` 에서 `s_ctrl` 을 돌려 캐시를 채우고(이 시점
  `firmware_ready` 가 false 라 하드웨어는 건드리지 않는다), subdev 등록은 그보다
  뒤인 5862 행이다. apply 로 가는 두 경로는 모두 등록 이후에야 열린다. 따라서
  가드는 무언가를 막고 있던 것이 아니라 도달 불가 구간을 지키고 있었다.

  플래그를 없애면 apply 는 무조건 적용이 되고, 호출부가 dirty 상태를 거짓으로
  세우는 관용구가 사라지며(#28), 읽기와 clear 사이에 동시 `s_ctrl` 이 유실될 창도
  함께 사라진다(#29). `firmware_ready` 는 독자가 5 곳으로 실제 판단에 쓰이므로
  그대로 둔다.

- 드라이버 버전 2.6 -> 2.7

### 검증
- 빌드: `./make-for-imx8` exit 0, `srcversion` 19824075B55FFF0DB6EF7CA(2.6) ->
  A490660F641EEB5577DD19B(2.7)
- 온타겟 (2026-08-21, pim-camera-v016, 720p_4ch ch0 ae_off·gain 512).
  2.6 과 같은 결정 신호로 회귀 없음을 확인했다:

  |  | `0x5002` | `0x5006` |
  | --- | --- | --- |
  | 2.7 콜드 정착 후 | 0x0290 manual | 0x0200 |
  | 2.7 respawn ×3 | 0x0290 manual | 0x0200 |
  | 2.7 respawn 후 15/25/40/55s | 0x0290 유지 | 0x0200 유지 |

  대조군 2.5 는 respawn 후 `0x0299`(AUTO)가 120 초 이상 유지되는 종착 상태다.

- **측정 주의**: 콜드 경로는 정착에 약 25 초가 걸린다. 실측 샘플:
  `t+10s 0x029c/0x0100` -> `t+15s 0x0290/0x0100` -> `t+25s 0x0290/0x0200`.
  15 초 이내에 읽으면 전이 중인 값을 잡는다. 이 레지스터를 보는 검사는 콜드
  기동 후 25 초 이상 기다려야 한다.

## [2.6] - 2026-08-21

### Fixed
- 수동 AE 설정의 실효 여부가 스트림 라이프사이클 순서에 따라 갈리던 것 (#26).
  `max9296_enable()` 의 enable 스레드는 AE/AWB/LSC 를 하드코딩으로 초기화한 뒤
  `max9296_apply_cached_controls()` 로 V4L2 캐시를 복원하는데, 그 복원 함수가
  `ctrl_cache.pending` 을 게이트로 쓰고 스스로 소모한다. `s_stream(1)` ->
  `max9296_stream_commit_locked()` 가 먼저 apply 해 pending 을 소모하면 이
  복원이 통째로 no-op 이 되고, 바로 위에서 쓴 하드코딩 AUTO(`0x5002=0x299`)가
  최종 상태로 남았다.

  콜드부트는 이쪽이 먼저 돌아 설정값(manual)이 이기고, 앱 재기동(respawn)은
  반대편이 먼저 돌아 설정이 소실됐다 - 같은 설정이 기동 순서에 따라 다르게
  동작했다. pim-check smoke 의 fhd_4ch ch0(ae_off·manual gain) bitrate 검증이
  콜드부트에서 백색 포화로 4/4 FAIL 한 원인이다.

  복원은 멱등해야 하는 동작이므로 소모성 게이트를 걸 이유가 없다. 하드코딩
  직전 상태와 무관하게 다시 적용하도록 `pending` 을 세우고 호출한다 -
  `max9296_stream_commit_locked()` 의 quick-restart 경로가 쓰는 관용구와 같다.

- 드라이버 버전 2.5 -> 2.6

### 검증
- 빌드: `./make-for-imx8` exit 0, `srcversion` 41D8E9E128B7BB8873D14D7(2.5) ->
  19824075B55FFF0DB6EF7CA(2.6)
- 온타겟 (2026-08-21, pim-camera-v016, 720p_4ch ch0 ae_off·gain 512).
  판정 신호는 `pkill` -> respawn 후 ch0 AE_CTRL(`bus2 @0x11 0x5002`) readback:

  |                    | 0x5002 | 0x5006 |
  | --- | --- | --- |
  | 2.5 콜드 기동 후   | 0x0290 manual | 0x0200 |
  | 2.5 respawn 후     | **0x0299 AUTO** | 0x0200 |
  | 2.6 콜드 기동 후   | 0x0290 manual | 0x0200 |
  | 2.6 respawn 3 회   | **0x0290 manual** | 0x0200 |

  2.5 는 SIGTERM 한 번으로 뒤집혔고 2.6 은 3/3 유지했다. 게인 미러
  `0x5006` 은 양쪽 모두 잔존한다. 2.6 상태에서 정상 녹화도 확인했다 -
  ch0 세그먼트 7.4MB(720p@30 gain 512)로, 백색 포화 시의 ~65kbps 와
  명확히 구분된다.

## [2.5] - 2026-08-20

### Fixed
- prepare 가 벤더 ISI capture 드라이버의 반환되지 않는 V4L2 전원 참조를 lease 로
  인수 (`0608424`). `imx8-isi-cap.c` 는 `s_power(1)` 만 호출하고 해제 경로가
  `s_stream(0)` 까지만 가서 `power_count` 가 단조 증가한다. 그래서 첫 카메라 기동
  이후의 모든 prepare 가 `-EBUSY` 로 막혔고 rebind 나 재부팅 외에 회복 경로가
  없었다. 실측: `s_power(1)` 14회 / `s_power(0)` 0회.

### Changed
- prepare **admission** 게이트가 `power_count` 대신 실제 `streaming` 여부로만
  거부한다. 이 BSP 에서 `power_count` 는 살아있는 소유자의 증거가 아니다.
  `max9296_cancel_prepare()` 의 게이트는 바꾸지 않았다 - 인수가 `power_count` 를
  0 으로 만들어 정상 흐름에서 그대로 동작한다.
- 드라이버 버전 2.4 → 2.5

### 검증
- 온타겟(pim-camera-v016): 누수 잔류 상태에서 prepare 성공, 그 구간 펌웨어
  다운로드 0건(`epoch` 불변 - warm 재사용 유지), cancel 후 재 prepare 성공,
  스트리밍 중에는 여전히 `-EBUSY`
- 보드 게이트 **G1~G4 전부 통과** (2026-08-21, 드라이버 2.5 한 버전). G4 는 사이클마다
  하드 리셋하는 방식으로 dual 50/50 + single 50/50 을 완주했고, 각 사이클이 펌웨어
  재다운로드와 `v4l2-ctl` 종료 상태를 함께 확인한다 (`docs/prepare-board-gate-v1.md`)

## [2.4] - 2026-08-12

### Added
- 읽기 전용 `health_raw` sysfs ABI: MAX9296 DES, RX3 GMSL link, MAX9295 SER
  management endpoint, AP1302 ISP HINF counter를 요청 시점에 한 번만 샘플링
- `tools/max9296_health_export.py`: 두 MAX9296 인스턴스의 raw snapshot을
  `/run/pim-camera/max9296.json` camera-health v1 문서로 원자적으로 변환
- DES/GMSL/SER/ISP/Sensor를 분리한 진단 상태와
  `configured_channel_mask`, `physical_present_mask`,
  `stream_domain_active_mask` 세 종류의 mask
- dual-wide 공유 stream domain, 독립적인 MAX9295/AP1302 remote probe branch,
  SER 귀속 불가 및 Sensor/ISP stall 모호성에 대한 단위 테스트

### Changed
- sysfs attribute 생성 실패 시 이미 생성한 attribute를 역순으로 회수
- 드라이버 버전 2.3 → 2.4

### Safety
- health read는 reset, power toggle, register write, module reload를 수행하지 않음
- health용 I2C read는 retry/log 없이 한 번만 시도하며 control mutex가 사용 중이면
  대기하지 않고 `busy:true`를 반환
- AR0234 deep DMA probe는 수백 ms 지연 가능성 때문에 이 shallow ABI에서 제외

## [2.1] - 2026-04-23

### Added
- **MCP4018 VCC power V4L2 컨트롤**: `mcp4018_power_ch0/ch1` (bool). MAX9295 MFP4 GPIO로 MCP4018 I²C-bus 게이트를 제어. 진단/디버그용 standalone handle
- **apply_channel_controls에서 led_flash replay**: 캐시된 `ch_ctrl->led_flash`를 AR0234 R0x3270으로 DMA write. firmware_ready 이전에 V4L2로 내려온 설정이 초기화 완료 후 자동 적용됨
- **apply_channel_controls에서 MCP4018 wiper replay**: 지정 port의 MFP4 GPIO를 열고 wiper를 쓴 뒤 닫는 원자 시퀀스를 함수 내부에서 수행. dual/single 모드 콜러가 포트 정보(ser_addr/host/wiper)를 넘겨 per-channel replay로 통합

### Changed
- **`V4L2_CID_MCP4018_WIPER/_CH1` handler 원자화**: s_ctrl 내부에서 MFP4 open → I²C write → MFP4 close를 원자적으로 수행. Port A/B가 host 0x2F를 공유해도 코드 차원에서 상호배제되어 address remap 없이 두 포트 독립 wiper 설정 가능
- **통합 로그 포맷**: `max9296_apply_channel_controls`가 채널+모드+결과+상세(AE/AWB/gain/exp/rot/mcp/wiper/delay)를 한 줄로 출력. 예: `ch0 dual applied ok(addr:0x12 ae:on ... mcp:on wiper:0x3f delay:0x00) ret:0`
- MCP4018 주석 정정: "VCC controlled by MFP4 HIGH" → "I²C-bus gate controlled by MFP4 (wiper is retained by the pot after gate closes)"
- 버전 번호: 2.0 → 2.1

### Removed
- `max9296_apply_cached_controls` 말미 중복 요약 로그 `cached controls applied (exp:%d)` 제거 (채널별 통합 로그로 대체)

### Notes
- **MCP4018 port 매핑**: 드라이버 내부 "CH0/CH1"은 local(Port A / Port B) 개념. adapter 2 → 전역 ch0/ch1, adapter 1 → 전역 ch2/ch3에 대응
- **replay gating**: flash enable bit(0x100)가 꺼진 채널은 MCP4018 write를 생략 → 미장착 보드에서 ENXIO 로그 방지
- **Single 모드**: led_flash는 CH0 슬롯(AP1302 firmware 라우팅), MCP4018은 `sensor->enable`로 active local port를 선택

## [2.0] - 2026-02-11

### Fixed
- **[CRITICAL] kthread_stop UAF**: `max9296_shared_init` 자연 종료 후 task_struct 자동 회수로 인한 kthread_stop UAF 패닉 수정. `get_task_struct()`/`put_task_struct()`로 참조 카운트 관리
- **[HIGH] 듀얼 모드 peer UAF**: sensor_B remove 완료 후 sensor_A 스레드의 freed memory 접근 패닉 수정. 4-phase remove 구조로 재설계 (peer threads → own threads → cleanup → V4L2)
- **[MEDIUM] kthread_stop soft lockup**: `ssleep()`/`msleep()` 중 `kthread_should_stop()` 미확인으로 인한 soft lockup 패닉 수정
- **probe 실패 경로 리소스 누수**: `get_task_struct()` 이후 probe 실패 시 스레드 및 task_struct 참조 누수 수정. `free_ctrls` 에러 경로에 클린업 추가

### Refactored
- 커스텀 `max9296_interruptible_sleep()` → `msleep_interruptible()` 표준 커널 API 전환
- kthread_stop 후 스레드 포인터 NULL 할당 추가

### Changed
- 버전 번호: 1.9 → 2.0

## [1.9] - 2026-02-09

### Fixed
- **usleep_range 타이밍 최적화**: `max9296_load_regs`에서 delay_ms 사용 시 범위 폭을 10%로 증가하여 커널 타이머 효율성 개선 (708줄)
- **매크로 안전성 개선**: `_FILE_` 매크로 정의에서 `__FILE__` 참조에 괄호 추가하여 매크로 전개 시 연산자 우선순위 문제 방지 (46줄)

### Changed
- 버전 번호: 1.8 → 1.9

## [1.8] - 2026-02-08 (추정)

### Added
- FSYNC 기반 FPS 제어 메커니즘 문서화 (V4L2_CTRL_GUIDE.md)

### Fixed
- 죽은 코드(`#if 0` 블록) 11개 완전 제거
- `max9286_set_ctrl_pixelrate` 함수명 오타 수정 → `max9296_set_ctrl_pixelrate`
- CI 빌드 테스트를 Linux 5.10 환경에서 실행하도록 수정

### Refactored
- 코드 스타일 정리 및 로직 개선

## [1.7] - 2026-02-07 (추정)

### Fixed
- rmmod 시 kthread use-after-free 에러 수정
- build-test와 auto-rereview-request 워크플로우 비활성화

### Added
- GitHub Actions 워크플로우 추가

## [1.6] - 2026-02-06 이전

### Added
- 초기 드라이버 구현
- MAX9296 GMSL2 Deserializer 지원
- AP1302 ISP 통합
- 듀얼 채널 per-channel V4L2 커스텀 컨트롤 지원
- FSYNC GPIO 기반 프레임 동기화 (1~120 FPS)
- 48개 V4L2 컨트롤 지원
  - 채널별 AE, AWB, Gain, Exposure 제어
  - 채널별 Flip (H/V) 제어
  - 채널별 이미지 튜닝 (Brightness, Contrast, Saturation, LSC)

---

## 버전 관리 규칙

- **Major.Minor** 형식 사용
- **Major**: 주요 기능 추가 또는 호환성 변경
- **Minor**: 버그 수정, 경미한 개선, 코드 정리

## 링크

- [소스 코드](https://github.com/jhw7500/max9296)
- [이슈 트래커](https://github.com/jhw7500/max9296/issues)
