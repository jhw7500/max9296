# max9296 — i.MX8MP GMSL2 카메라 드라이버

MAX9296 GMSL2 Deserializer + AP1302 ISP + AR0234 센서 카메라를 i.MX8MP에
연결하는 Linux V4L2 subdev 드라이버다. NXP BSP 커널 5.10.35(Yocto hardknott)용
아웃오브트리 모듈로 빌드한다.

```
AR0234 Sensor -> AP1302 ISP -> MAX9295 Serializer
              -> GMSL 케이블 -> MAX9296 Deserializer
              -> i.MX8MP CSI2 / ISI / DMA -> GStreamer
```

| 항목 | 값 |
|---|---|
| 드라이버 버전 | 2.12 (`SW_VERSION`, `max9296.c:46`) |
| 대상 커널 | linux-imx 5.10.35 (NXP BSP) |
| vermagic | `5.10.35-lts-5.10.y+g2fce14defc04 SMP preempt mod_unload modversions aarch64` |
| DT compatible | `maxim,max9296` |
| 라이선스 | GPL |
| 미디어 포맷 | `MEDIA_BUS_FMT_UYVY8_2X8` |
| 필요 펌웨어 | `v4l-ap1302-ar0234.fw` |

---

## 처음 오셨다면

1. **쓰는 법** → [`V4L2_CTRL_GUIDE.md`](V4L2_CTRL_GUIDE.md) — 런타임 제어의 중심 문서다.
   subdev 노드 ↔ 채널 매핑, 컨트롤 ↔ AP1302 레지스터 매핑, 고정점 스케일, 적용 절차가 있다.
2. **뭐가 바뀌었나** → [`CHANGELOG.md`](CHANGELOG.md)
3. **왜 그렇게 됐나** → `docs/` 아래 ABI 규격과 보드 실측 문서 (§문서 지도)

---

## 빌드

호스트별 경로는 저장소에 없다. 처음 한 번만 `.env`를 만든다.

```bash
cp .env.example .env       # 편집기로 열어 경로를 채운다
./make-for-imx8            # 빌드
./make-for-imx8 clean      # 정리
```

`.env`는 `.gitignore` 대상이라 호스트마다 값이 달라도 커밋이 충돌하지 않는다. 채워야
할 항목의 정본은 `.env.example`이다.

| 변수 | 무엇인가 | 비울 수 있나 |
|---|---|---|
| `SDK_LOC` | Yocto SDK 설치 위치 | 아니오 |
| `SDK_NAME` | SDK 타깃 이름 (`cortexa53-crypto-poky-linux`) | 아니오 |
| `KERNEL_SRC` | 커널 **소스 트리** | 아니오 |
| `KBUILD_OUTPUT` | 커널 **빌드 디렉터리** | 예 — 결합형 트리면 비운다 |

`.env`가 없거나 위 셋 중 하나가 비면 빌드 전에 멈추고 무엇을 채워야 하는지 알려준다.

래퍼(`./make-for-imx8`)를 거치면 우선순위는 **환경변수 > `.env`**다. 일회성으로 다른
트리에 빌드하려면 `.env`를 고치지 말고 앞에 붙인다.

```bash
KERNEL_SRC=/다른/커널/소스 KBUILD_OUTPUT=/다른/커널/빌드 ./make-for-imx8
```

래퍼 없이 `make`를 직접 부르면 `.env`를 그대로 읽고, 명령줄 변수가 그보다 우선한다
(CI가 이 경로를 쓴다).

```bash
make KERNEL_SRC=/usr/src/linux-headers-5.10.0-generic
```

### 소스 트리와 빌드 디렉터리

커널 외부 모듈에는 둘 다 필요하다 (`make -C $KERNEL_SRC O=$KBUILD_OUTPUT M=$PWD`).
Yocto처럼 **나뉜** 트리면 둘을 각각 주고, 배포판 `linux-headers`나
`/lib/modules/$(uname -r)/build`처럼 **결합형**이면 `KERNEL_SRC`만 주고 `KBUILD_OUTPUT`은
비운다 — 비면 `O=`가 붙지 않는다. 형제 저장소 `sc16is7xx`와 같은 방식이고, 기본 소스
트리도 같다.

| | 소스 트리 | 빌드 디렉터리 |
|---|---|---|
| 최상위 `Makefile` | `VERSION = 5` | `scripts/mkmakefile`이 만든 2줄 stub |
| `arch/arm64/configs/` | 있음 | **없음** |
| `.config`, `include/config/auto.conf` | **없음** | 있음 |

나뉜 트리인데 소스만 주면 커널이 이렇게 거절한다. 저장소 문제가 아니라 경로 문제다 —
빌드 디렉터리는 `find <yocto루트> -path '*include/config/auto.conf'`로 찾는다.

```
ERROR: Kernel configuration is invalid.
       include/generated/autoconf.h or include/config/auto.conf are missing.
```

SDK 환경설정 파일(`${SDK_LOC}/environment-setup-${SDK_NAME}`)이 없으면 즉시
중단하고 확인할 경로를 알려준다.

산출물은 저장소 루트의 `max9296.ko`다. 빌드 산출물은 모두 `.gitignore` 대상이라
커밋되지 않는다.

**부수 효과 — clangd:** 빌드가 성공하면 `.cmd` 파일만 파싱해서
`compile_commands.json`을 자동 갱신한다(컴파일 없음, 약 0.05초). 호스트 종속
경로를 담으므로 커밋하지 않고 각자 빌드할 때 생성된다. clangd가 GCC 전용 플래그를
무시하려면 저장소의 `.clangd`도 함께 필요하다.

갱신을 건너뛰는 경우가 몇 가지 있다 — 인자에 `clean`/`distclean`/`mrproper`/`realclean`이
섞였을 때, 빌드가 실패했을 때, `gen_compile_commands.py`를 못 찾았을 때(`CC_GEN`으로
지정 가능). 이때 기존 DB가 있으면 "직전 성공 빌드 기준이라 낡았을 수 있다"고 알리고,
DB가 아예 없으면 조용히 넘어간다.

**현재 빌드 상태:** 깨끗한 체크아웃에서 error 0 / warning 15. 경고는 전부
`-Wunused-function`(미사용 정적 함수)이다.

---

## 테스트

```bash
bash tests/run_health_tests.sh
```

이 하나가 진입점이고 18개 테스트 파일을 모두 돌린다. **보드가 필요 없다.** 대신
호스트에 `cc`, `python3`, `git`, `jq`, `rg`(ripgrep)가 있어야 한다.

보드 없이 도는 방식은 테스트마다 다르다 — 일부는 `tests/fixtures/`의 가짜
`v4l2-ctl`/`media-ctl`/`i2ctransfer`/`perf`를 `PATH`에 얹고, 일부는 `MAX9296_COMPARE_*`
환경변수로 스텁을 주입하며, 일부는 `max9296.c`를 **텍스트로 읽어 정적 검사**한다.

| 테스트 | 방식 | 검증 대상 |
|---|---|---|
| `run_360p_policy_test.sh` | C 단위 테스트 | `max9296_360p_policy.h` 41 checks — 모드별 FPS 상한(360p 120 / HD 100 / FHD 30), 고속 수동 노출이 거부 없이 경고하는지, HD 상한 상향이 360p 고속 preview 경로로 새지 않는지, full-FOV ROI 정규화. 제한 빌드(`-DMAX9296_360P_MAX_FPS=30U -DMAX9296_HD_MAX_FPS=30U`)로 2차 컴파일까지 돈다 |
| `max9296_exposure_failure_test.py` | 실제 C 함수 추출·오류 주입 | 노출 쓰기 실패의 오류 반환·캐시 보존·스트림 유지, 재적용 실패 후 펌웨어 재초기화 없는 STREAMON 재시도 |
| `max9296_cold_init_epoch_test.py` | 실제 prepare·레지스터 표 실행 | 세션 override 폐기·초기화 실패 뒤 같은 전원 주기의 콜드 초기화 차단, 전원 리셋 뒤 재시도 |
| `max9296_isp_boot_test.py` | 실제 C 함수 추출 + **정적 소스 검사** | AP1302 기동 확인(#110)의 단계별 판정, 불일치 재읽기 예산, 두 ISP 모두 판정, 단일 모드 주소. 펌웨어 다운로드 전후 배치와 `health_raw` 무읽기 계약은 소스 구조로 고정한다. 실기 기동 타이밍은 보드 검증의 몫이다 |
| `run_pair_health_test.sh` | C 단위 테스트 | `max9296_pair_health.h`의 순수 판정 — 듀얼 쌍 HINF 대조, 판정 가능 구간, fault-first 로그 정책. 무엇을 왜 고정하는지는 그 파일의 주석이 정본이고, 구간과 로그의 ABI 정의는 [`docs/health-raw-v1.md`](docs/health-raw-v1.md)에 있다 |
| `max9296_pair_health_source_test.py` | **정적 소스 검사** | 호스트 테스트가 닿지 않는 `max9296_pair_verdict_locked()`와 그 호출부의 합성 계약을 소스 구조로 고정한다. 각 검사가 무엇을 지키는지는 그 파일의 주석이 정본이며, 어긴 변경은 여기 적어두지 않아도 빨개진다 |
| `max9296_prepare_test.py` | **정적 소스 검사** | prepare 생명주기·전원 소유권 계약이 소스에 있는지. 하드웨어 동시성은 실기 테스트가 권위임을 자체 docstring이 명시한다 |
| `max9296_probe_cleanup_test.py` | **정적 소스 검사** | probe 게시의 원자성, V4L2 등록이 마지막인지 (소스 오프셋 비교) |
| `max9296_360p_zoom_exposure_test.py` | **정적 소스 검사** | 360p 모드, 노출 경고, 공통 zoom factor 계약 |
| `max9296_health_export_test.py` | 픽스처 | `health_raw` 익스포터 24 checks |
| `build_360p_candidates_test.sh` | mock repo 빌드 | 후보 빌드 3회 + 기존 `max9296.ko`의 sha256 바이트 보존. **추적 파일 14개의 git 실행 비트(100755)도 게이트한다** |
| `cam_fps_stack_mode_test.sh` | PATH 픽스처 | 계층별 FPS 모드 분류·readback + `pass120` 판정 (예: 115.0 → `loss_pct=4.2 pass120=0`) |
| `cam_360p_resource_test.sh` | PATH 픽스처 | 리소스 수집 capability와 메트릭 계약 (DDR PMU 유무, dmesg 링버퍼 wrap) |
| `run_360p_readout_compare_test.sh` | 환경변수 스텁 | 비교 러너가 운영 상태를 복원하는지 |
| `uyvy_frame_check_test.py` / `rgb565_frame_check_test.py` | 합성 프레임 | 유효성·**green 지배(>0.80)**·stride·절단 검사 |

두 가지 주의:

- `run_360p_readout_compare_test.sh` 실행 중 나오는 `ERROR: production restore failed`는
  **실패 경로를 일부러 태우는 픽스처**다(문자열 출처는
  `tools/run_360p_readout_compare.sh`). 러너 자체는 `PASS`로 끝난다.
- `build_360p_candidates_test.sh`가 추적 파일 14개의 git 실행 비트(100755)를 게이트한다.
  목록의 정본은 그 파일 머리의 `for executable in` 블록이다 — `tools/`의 스크립트 4개와
  `tests/fixtures/*` 10개. 목록에 있는 파일의 `+x`가 빠진 채 커밋되면 이 테스트가 깨진다.
  `tools/`의 나머지 파일은 게이트 대상이 아니고 mode가 섞여 있다 —
  `run_360p_readout_compare.sh`·`max9296_health_export.py`는 100755이고, `cam_fps_*.sh` 넷과
  `cam_hard_reset.sh`·`cam_prepare_gate.sh`는 100644라서 `bash`로 부른다.

---

## 런타임 인터페이스

### 모듈 파라미터

| 파라미터 | 타입 | 권한 | 초기값 | 설명 |
|---|---|---|---|---|
| `firmware` | `charp` | `0444` | `""` | 로드할 펌웨어 이미지. 비어 있으면 `v4l-ap1302-ar0234.fw`로 폴백한다 |
| `debug` | `int` | `0644` | `0` | 디버그 메시지 |
| `fsync_grid` | `bool` | `0444` | `1` | FSYNC 펄스의 다음 상승 에지를 절대 시각 격자(직전 예정 시각 + 주기)로 잡고 FSYNC 스레드를 실시간 우선순위로 돌린다. 상승 에지가 주기의 1/8 넘게 늦으면 그 에지부터 격자를 다시 잡아 간격이 주기의 7/8 아래로 줄지 않게 한다. `0` 이면 #120 이전의 상대 대기·일반 우선순위 |
| `trigger_no_skip` | `bool` | `0444` | `1` | 모든 모드에서 AP1302 트리거 어긋남 한도 `0x6112`·`0x6116` 을 0 으로 쓴다. `0` 이면 #120 이전처럼 고 fps 창에서만 `0x6112` 를 0 으로 쓴다 |
| `csi_rate` | `int` | `0444` | `0` | 역직렬화기 CSI 출력 속도. `0` 이면 모드 표 값을 쓴다. `10` 이면 레인당 1000 Mbps(`0x0320=0x2a`)로 내고, 같은 표 적재에서 `0x0331` 의 bits 7:4 를 1010(데이터 레인 bits 7:6 = 10)으로 바꾸고 bits 3:0 은 표 값대로 둔다. 2채널 표(`0x0331=0xF0`)에서는 `0xA0` 이 된다. `0x0331` 행이 없는 모드 표(단일 채널 `_720p_30fps_L`/`_R`)는 `0x0320` 을 `0x2a` 로 바꿔 쓴 바로 뒤에 `0x0331=0xA0` 을 더 쓴다(NOTICE 로그 1줄, #128). 두 i.MX CSI 수신부 266 MHz dtb 와 ISP 펌웨어 450c 를 전제로 한다. 그 밖의 값은 경고를 한 번 남기고 `0` 으로 다룬다. 측정 기록은 `artifacts/board-20261211-issue126/`(#126)·`artifacts/board-20261213-issue128/`(#128) |
| `fsync_pulses` | `ulong` | `0444` | `0` | 적재 뒤 낸 FSYNC 상승 에지 수(모든 인스턴스 합). 실제 펄스율 측정용 |
| `fsync_late` | `ulong` | `0444` | `0` | 주기의 1/8 넘게 늦어 격자를 다시 잡은 펄스 수(모든 인스턴스 합). `fsync_grid=0` 이면 늘지 않는다 |
| `fsync_spin_us` | `uint` | `0444` | `300` | `fsync_grid` 일 때 FSYNC 스레드가 격자 시각보다 이만큼(us) 일찍 깨어 `max9296_power_lock` 밖에서 기다린 뒤 상승 에지를 낸다. 타이머 깨어남 지연(수십 us)이 에지에 실리지 않게 한다. 주기의 1/8 을 넘으면 1/8 로 자른다. `0` 이면 끈다 |
| `fsync_lat_hist` | `ulong` 배열 8칸 | `0444` | `0` | 상승 에지가 격자 시각보다 늦은 정도의 분포(모든 인스턴스 합). 칸은 10·25·50·100·250·500·1000us 이하와 그 초과 |

`fsync_grid`·`trigger_no_skip` 은 적재할 때만 읽고, `fsync_spin_us` 는 적재할 때만 정할 수 있다. 이전 동작으로 돌아가려면
`/etc/modprobe.d/` 에 `options max9296 fsync_grid=0 trigger_no_skip=0` 을 두고 모듈을 다시 올린다.
`csi_rate` 도 적재할 때만 읽는다. 켜려면 `options max9296 csi_rate=10` 을 두고 모듈을 다시 올린다.

> `modinfo`는 `debug`를 `default: 1`로 표시하지만 **실제 초기값은 0**이다
> (`max9296.c:53` `static int debug;`, 다른 대입 없음). `MODULE_PARM_DESC` 문자열이
> 낡았다.

### sysfs (`/sys/bus/i2c/devices/<adapter>-0048/`)

`<adapter>`는 Linux i2c 어댑터 번호다 (DT의 `&i2c2` → 어댑터 1).

| 속성 | 권한 | 설명 |
|---|---|---|
| `prepare` | rw | GStreamer가 V4L2 그래프를 열기 전 한 도메인을 초기화하는 블로킹 요청 → [`docs/parallel-prepare-v1.md`](docs/parallel-prepare-v1.md) |
| `health_raw` | r | 하드웨어 블록별 raw evidence (읽을 때만 샘플링) → [`docs/health-raw-v1.md`](docs/health-raw-v1.md) |
| `link_status` | r | **끊긴 채널의 비트마스크** (bit0=ch0 … bit3=ch3). `0`=전부 정상, `-1`=미확인. 값이 클수록 좋은 게 아니다 |
| `enable` | rw | 채널 enable 마스크. 값이 바뀌면 prepare fingerprint를 stale로 표시한다 |
| `rotate` | rw | 값을 저장·조회만 하고 드라이버가 소비하지 않는다. **실제 회전은 이 노브가 아니라 `hflip_chX`/`vflip_chX` 컨트롤이 담당**한다 (아래 참조) |

`prepare` 성공은 SERDES 테이블·AP1302 펌웨어·후속 설정이 끝났다는 뜻일 뿐이다.
프레임이 흐른다거나 GMSL 링크가 정상이라는 뜻이 **아니다**. CSI 출력이나 FSYNC를
켜지도 않는다.

### V4L2 컨트롤

공통 컨트롤(`crop_enable`, `exp_time`, `dz`, `dz_x`, `dz_y`, `hue`,
`power_line_frequency`)과 채널별 ISP 컨트롤(`ae_on_chX`, `gain_chX`,
`exp_time_chX`, `brightness_chX`, `led_flash_chX` …)이 있다.
전체 목록과 레지스터 매핑, 고정점 스케일(256=1.0 / 4096=1.0)은
[`V4L2_CTRL_GUIDE.md` §3](V4L2_CTRL_GUIDE.md)에 있다.

**회전**은 `hflip_chX`/`vflip_chX` 두 컨트롤로 한다. 드라이버가 둘을 합쳐
AP1302 `ROTATION(0x100c)`에 쓴다 — `0`=없음, `1`=H, `2`=V, `3`=180°.
**임의 각도(90°/270°)는 지원하지 않는다.** sysfs `rotate`는 이 경로와 무관하다.

```bash
v4l2-ctl -d /dev/v4l-subdev2 -c hflip_ch0=1,vflip_ch0=1   # ch0 180°
```

### 해상도와 FPS

| 카메라당 출력 | single 폭 | dual 폭 | `max_fps` | 노출 쓰기 안전 상한 |
|---:|---:|---:|---:|---:|
| 1920x1080 | 1920x1080 | 3840x1080 | 30 | 30 |
| 1280x720 | 1280x720 | 2560x720 | 100 | 30 |
| 640x360 | 640x360 | 1280x360 | 120 | 30 |

`cam_width`/`cam_height`가 출력 크기를 정하고, `crop_enable`/`dz`는 그 안에서
디지털 확대·중심 조준만 한다 — 출력 해상도를 바꾸지 않는다.

> 위 `max_fps`는 **모드 표 상한**이다(`over mode max` 경고가 시작되는 값. 열거는 모든
> 모드에서 1~120 FPS를 광고한다). 그 FPS가 실제로 전달된다는 보장도, 상위 스택이 그 조합을 지원한다는
> 보장도 아니다. 640x360의 120이 모드 표 상한이지 실측은 113~115인 것과 같은 성격이다.
> 이를 넘는 요청도 120 FPS(AR0234 정격, 하드 한계)까지는 거부하지 않는다(아래 노출 항목).

---

## 배포

`update_bin.sh`는 빌드된 `max9296.ko`를 사내 배포 패키지 저장소에 복사하고
바이너리 매니페스트를 맞춘다. 기본 대상은 이 저장소와 나란히 있는 `pim-package-jhw`
이며 `--pim-dir` 또는 `PIM_PACKAGE_DIR`로 바꾼다. 그 저장소가 없으면 쓸 일이 없다.
옵션은 `./update_bin.sh --help`로 확인한다.

### `.ko` 해시는 소스 내용만의 함수가 아니다

같은 드라이버인데 `sha256`이 달라지는 경우가 둘 있다. 둘 다 실측이다.

- **주석·문서만 바꿔도 바뀐다.** PR #95는 `max9296.c`의 주석과 문서만 고쳤는데 `.ko`가
  `4a002c3ecfff…` → `5f1cf39eadbc…`로 바뀌었다(크기는 1,100,096 그대로). 이 소스는 줄번호에
  의존하는 것을 쓴다 — `__LINE__`을 printk 인자로 넘기고(`grep -c __LINE__ max9296.c`),
  `WARN_ON`은 커널 bug table에 줄번호를 싣는다(`grep -cE '\bWARN_ON\b' max9296.c`). 그래서
  줄이 밀리면 컴파일된 값이 따라 바뀐다 — 다만 **어느 것이 원인인지는 분리하지 않았다.**
  개수는 적지 않는다. 편집마다 달라지고 그것을 잡아 줄 테스트가 없다.
- **빌드 경로가 달라도 바뀐다.** 바이트 단위로 동일한 트리(`cmp`로 확인)를 다른 디렉터리에서
  빌드하면 또 다른 해시가 나온다. 모듈에 빌드 경로 문자열이 박혀 있고, 소스도 `__FILE__`을
  쓴다(`grep -c __FILE__ max9296.c`). 이쪽은 줄 이동과 무관하다.

두 경우 모두 **`srcversion`과 `version`은 그대로였다.**

여기서 안전하게 말할 수 있는 것은 하나다: **해시 불일치는 소스가 다르다는 증거가 아니다.**
바이트 동일한 재현이 필요하면 그 아티팩트를 만든 체크아웃에서 빌드한다. 이 저장소는 빌드
경로를 정규화하지 않는다.

**그 이상의 판정 규칙은 적지 않는다.** 쓸 만해 보이는 값들이 각각 답하지 못하는 것이 있다.

- `srcversion`은 위 실측 **둘 모두에서 불변**이었으므로 어느 쪽도 구별하지 못한다.
- 매니페스트의 `source.commit`은 **운영자의 주장**이다. `update_bin.sh`는 바이트가 달라졌을
  때 저장소의 현재 HEAD를 적고(`rev-parse --short=7 HEAD`), 작업트리가 더러우면 경고만 하며,
  아티팩트에서 커밋을 유도하지 않는다. 오래된 `.ko`를 커밋을 옮긴 뒤 복사하면 그 커밋으로
  잘못 귀속된다.

따라서 "이 `.ko`가 어느 소스에서 나왔나"는 **빌드한 사람이 보증하는 것**이고, 매니페스트는
그 보증을 기록하는 자리다. 아티팩트만 보고 역산할 수 있는 값은 없다.

---

## 문서 지도

| 문서 | 내용 |
|---|---|
| [`V4L2_CTRL_GUIDE.md`](V4L2_CTRL_GUIDE.md) | 런타임 제어 가이드 (중심 문서) |
| [`CHANGELOG.md`](CHANGELOG.md) | 변경 이력 (Keep a Changelog / SemVer) — 버전 이력의 정본 |
| [`RELEASE_NOTES.md`](RELEASE_NOTES.md) | 릴리즈 요약 (일부 버전만 수록) |
| [`docs/v4l2-controls-guide.md`](docs/v4l2-controls-guide.md) | 컨트롤 요약본 (318줄). 같은 주제를 다루므로 상세는 위 `V4L2_CTRL_GUIDE.md`를 본다 |
| [`docs/reports/`](docs/reports/) | 날짜별 검토 결과 보고 |
| [`docs/health-raw-v1.md`](docs/health-raw-v1.md) | 읽기 전용 health ABI v1 |
| [`docs/parallel-prepare-v1.md`](docs/parallel-prepare-v1.md) | 병렬 prepare ABI v1 (영문) |
| [`docs/prepare-board-gate-v1.md`](docs/prepare-board-gate-v1.md) | prepare 보드 게이트 G1~G4 실측 (전부 통과) |
| [`docs/360p-readout-120fps-validation.md`](docs/360p-readout-120fps-validation.md) | 640x360 readout / crop / 120 FPS 보드 검증 |
| [`docs/fps-limit-analysis.md`](docs/fps-limit-analysis.md) | FHD 60fps가 안 되는 이유 (실측 분석) |
| [`docs/exposure-limits.md`](docs/exposure-limits.md) | 노출 시간 상·하한 실측과 측정법 (해상도·fps별, `0x2028` 조절 포함) |
| `docs/imx8mp-evk.dts`, `docs/imx8mp.dtsi` | 참고용 디바이스 트리 |
| [`dw100-spike/REPORT.md`](dw100-spike/REPORT.md) | i.MX8MP Dewarp(dw100) 백포팅 타당성 스파이크 — 결론: 타당 |
| `artifacts/` | 보드 자격 시험의 검토된 증적 (원시 로그·백업은 제외 — 위 §알려진 제약) |
| `.github/workflows/` | CI. `build-test.yml`이 커널 모듈 빌드·`modinfo`·심볼·정적 분석을 돌린다 |

`tools/` 12개는 보드에서 쓰는 측정·복구 스크립트다 — 계층별 FPS 측정
(`cam_fps_stack.sh`, `cam_fps_probe.sh`, `cam_fps_matrix.sh`, `cam_fps_watch.sh`),
파이프라인 초기화(`cam_hard_reset.sh`), prepare 게이트 실측(`cam_prepare_gate.sh`),
리소스 샘플링(`cam_360p_resource.sh`), 360p 후보 빌드(`build_360p_candidates.sh`),
readout 비교(`run_360p_readout_compare.sh`), health 익스포트
(`max9296_health_export.py`), 프레임 검사(`uyvy_frame_check.py`,
`rgb565_frame_check.py`).

> ⚠️ `cam_hard_reset.sh`와 `cam_prepare_gate.sh`는 **파괴적이다.**
> `tools/cam_hard_reset.sh`는 `-s`로 `cam-operate.service`를 정지시키고 `-S`로 기동하며,
> 종료 코드 2는 "복구 불가(모듈 refcnt 음수 — 재부팅 필요)"를 뜻한다. `cam_prepare_gate.sh`는
> 스스로 헤더에 파괴적 시험임을 명시한다. 운영 중인 보드에서 무심코 돌리지 말 것.
>
> ⚠️ **같은 이름의 다른 스크립트가 있다.** pim-package가 배포하는
> `/opt/pim/bin/cam_hard_reset.sh`는 위 도구가 아니라 **deprecated 호환 경계**이고, 그
> 머리말이 `-s`/`-S`가 더는 서비스를 제어하지 않는다고 적는다(`cam-recoveryctl`에 요청을
> 전달한다). 보드에서 부를 때는 **어느 경로의 파일인지 확인한다** — 두 파일은 basename이
> 같고 동작이 반대다.

---

## 알려진 제약

- **640x360의 120 FPS는 모드 표 상한이지 전달 보장이 아니다.** 실측은 113~115 FPS이고
  운영 기본 선택은 640x360@30이다. 120 FPS fragment는 활성 채널의
  `LED_FLASH_CONTROL(0x3270)` delay를 0으로 설정해야 한다.
- **노출(`EXP_TIME 0x500c`) 안전 상한은 모든 모드에서 30 FPS다.** 그 위의 모드-유효
  FPS에서는 거부하지 않고 `action=write` 경고를 남긴 뒤 쓴다. 경고 구간은
  `안전 상한 < fps ≤ 120`다. FPS 요청 자체는 1~120만 받고(0과 121 이상은 `-EINVAL`, 120은 AR0234 정격),
  모드 `max_fps`(표의 값)를 넘는 요청도 거부하지 않고 경고 후 진행한다 — 검증되지 않은
  구간이며 실제 속도는 낮을 수 있다. 640x360의 0x2020 창은 31~120이다.
- **`exp_time` 값 자체에는 상한이 없다** (`0 ~ INT_MAX`, 기본 10000). frame period
  초과는 두 FPS 구간 모두에서 보고하지만 **경계 판정이 다르다** — 안전 상한 초과
  구간은 위 경고의 `over_period` 필드가 `exposure >= frame period`로, 안전 상한 이하
  구간은 별도 `exposure write above frame period` 경고가 `exposure > frame period`로
  낸다. 따라서 `exposure == frame period`인 경우(30 FPS의 33,333 us — 곧 `0x2028`
  펌웨어 기본값)는 **안전 상한 초과 구간에서만** 보고된다. 후자는
  `printk_ratelimited`라 버스트에서 일부가 누락되므로 로그 건수를 계수 근거로 쓸 수
  없다. 값은 클램프하지 않으므로 타당성은 호출자가 판단한다.
- 0 FPS, 121 이상 FPS, 잘못된 검증 상한은 I2C 전에 `-EINVAL`로 거부한다. 모드
  `max_fps`를 넘는 FPS는 거부하지 않는다(위 항목).
- **1920x1080은 30 FPS를 넘길 수 없다.** 1080p 모드의 라인타임 26.27 us로는 60 FPS
  트리거 주기 안에 한 프레임을 못 읽어 AP1302가 정수 트리거 분주로 떨어지고, 요청을
  올릴수록 오히려 나빠진다(40 → 19.9, 60 → 19.8 FPS). 여는 데는 센서 라인타임과 ISP
  클럭 트리가 함께 정합된 벤더 펌웨어가 필요하다 — blob의 `HINF_MIPI_FREQ`만 올리면
  동반 PLL·분주비가 맞지 않아 ISP 출력이 0이 된다
  ([`docs/fps-limit-analysis.md`](docs/fps-limit-analysis.md)).
- SoC 정지 이력이 있는 수동 WB(`0x510a`) 쓰기는 구현하지 않았다.
- **한쪽 인스턴스만 `unbind`/`bind` 하는 것은 지원하지 않는다.** probe가 그 인스턴스의
  power-down 라인을 다시 assert하는데, 그것을 해제하는 호출은 `max9296_set_power()`의
  `run == true` 분기 뒤에 있고 peer가 전역 전력 참조를 쥐고 있으면 그 분기를 타지 않는다.
  이 BSP의 캡처 드라이버는 `s_power(1)` 참조를 반납하지 않으므로 그 상태가 평상 상태다.
  결과는 역직렬화기가 꺼진 채 남는 것이고, prepare는 `-ENODEV`와 함께 원인·복구를 알리고
  첫 I2C 쓰기 전에 멈춘다. **복구는 모듈 재적재 또는 `cam-operate.service` 재기동이다.**
  이 저장소의 `tools/cam_hard_reset.sh`가 그 재적재를 수행하므로(`rmmod` → `modprobe
  max9296`) 유효한 복구 수단이다. 반면 pim-package가 배포하는
  `/opt/pim/bin/cam_hard_reset.sh`는 같은 basename의 **다른 파일**이고 deprecated 호환
  경계이므로 — 모듈을 직접 다루지 않고 `cam-recoveryctl`에 요청만 전달한다 — 그쪽을
  복구 수단으로 가정하지 않는다. 위 `## 문서 지도` 절의 ⚠️ 경고를 함께 본다.
  거부는 `powerdown-gpios`를 선언한 보드에만 적용된다(핀이 없으면 이렇게 꺼지지 않는다).
  측정과 한계는 이슈 #96.
- **보드 증적은 `artifacts/` 아래에 있지만 전부는 아니다.** `.gitignore`가
  `artifacts/board-*/raw/`, `**/backup/`, `**/edgeconf-*.json`을 제외한다 — 원시 로그와
  백업에 배포 경로·자격증명이 섞일 수 있어서다. 검토된 요약과 증적만 커밋한다.
- 버전 이력은 `CHANGELOG.md`가 정본이다. `RELEASE_NOTES.md`는 일부 버전만 담는다.
