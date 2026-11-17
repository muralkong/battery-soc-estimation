# Battery SOC Estimation Lab · SOC 추정 오차 실험실

<!-- generated-demo-preview -->
![실행 결과 미리보기](docs/preview.svg)

**실행 결과:** [예제 보고서](examples/demo/report.html) · **실행/EXE 빌드:** [BUILDING.md](BUILDING.md)

보고서는 저장소를 내려받은 뒤 브라우저로 열면 됩니다. 그림은 포함된 합성 데이터 또는 설계 예제의 실제 계산 결과입니다.
<!-- end-generated-demo-preview -->

동일한 전류·전압 입력으로 **전류 적산**과 **휴지 구간 OCV 보정**을 비교하는 재현 가능한 수치 실험입니다. 초기 SOC 오차·전류센서 바이어스·잡음을 바꿔 추정 궤적과 오차를 직접 확인할 수 있습니다. EKF나 딥러닝 구현으로 표현하지 않습니다.

## 실행

Python 3.10 이상, 외부 패키지 없음. 이 폴더에서:

```bash
python app.py --demo --output output
python app.py --config data/demo_config.json --current-bias-a 0.15 --output biased-output
python app.py --demo --initial-estimate-pct 85 --output good-initial-output
python app.py --input data/sample_trace.csv --output replay-output
python -m unittest discover -s tests -v
```

브라우저에서 `output/report.html`을 여십시오. SOC 궤적, 오차, 전류 프로파일, 보정 시점과 파라미터가 표시됩니다. `metrics.json`, `input_trace.csv`, `estimates.csv`를 함께 생성합니다. 모든 실행은 로컬에서 완료됩니다.

## 실험 설계

기본 합성 실험은 30 Ah, 8시간, 10초 간격(2,881개 샘플)입니다. 실제 초기 SOC 85%, 추정 초기값 97%, 전류 바이어스 +0.08 A, 전류 잡음 표준편차 0.04 A, 전압 잡음 표준편차 1.5 mV를 사용합니다. 난수 시드 42로 재현합니다. 모든 수치는 **실험용 설정**입니다.

| 시간 구간 h | 이상적인 전류 A |
|---|---:|
| 0–0.5 | 0 |
| 0.5–2 | -3 |
| 2–2.5 | 0 |
| 2.5–3.5 | +2 |
| 3.5–5 | -4 |
| 5–5.5 | 0 |
| 5.5–7 | -2 |
| 7–8 | 0 |

**양수는 충전, 음수는 방전**입니다. 시간 경계에서는 샘플 사이 전류를 선형 보간하므로 완전한 수직 계단 대신 한 샘플 간격의 램프가 됩니다. 기준 SOC도 동일한 사다리꼴 적분으로 생성해 수치 적분법 차이가 비교 결과에 섞이지 않게 했습니다.

전압 생성은 `V = OCV(SOC_true) + I_true × R + voltage_noise`입니다. 전류 입력은 `I_measured = I_true + bias + current_noise`입니다. 예제 OCV는 LFP의 평탄부를 단순화한 **직접 정의한 합성 곡선**이며 실제 셀 특성표가 아닙니다.

## 두 추정 방식

전류 적산은 `SOC[k] = SOC[k-1] + ((I[k-1]+I[k])/2) × Δt × 100/(3600 × Q_Ah)`를 사용하고 0–100%로 제한합니다.

OCV 보정 방식은 동일한 전류 적산에 다음 규칙을 추가합니다.

1. 측정 전류 절댓값이 0.30 A 이하인 상태가 300초 이상 유지되는지 검사합니다.
2. 최근 휴지 구간 전압의 평균을 예제 OCV 역함수에 대입합니다.
3. `SOC_corrected = (1-gain) × SOC_predicted + gain × SOC_OCV`로 보정합니다. 기본 gain=0.8입니다.
4. 각 연속 휴지 구간에서 한 번만 보정합니다.

추정 함수는 `reference_soc_pct`와 `true_current_a`를 추정 계산에 사용하지 않습니다. 기준 SOC는 계산 후 오차 평가에만 사용합니다. 이를 확인하는 데이터 누출 방지 시험을 포함합니다.

## CSV 입력

필수 열은 `time_s,current_a,voltage_v`, 선택 열은 `reference_soc_pct,true_current_a`입니다. 전압은 이 예제 OCV 모델과 같은 **단일 셀 전압**입니다. 팩 전압을 직접 넣지 마십시오. time_s는 비음수·엄격한 증가이며 2개 이상 샘플이 필요합니다. UTF-8 BOM을 지원하고 NaN/무한대·중복 시각은 거부합니다.

기준 SOC가 없는 데이터에는 RMSE를 만들지 않습니다. 기준 SOC가 일부 행에만 있으면 해당 행만 평가합니다. 이 경우 마지막 오차는 마지막 기준 라벨이 있는 시점의 오차입니다. 불규칙 샘플의 RMSE는 시간 가중이 아닌 **샘플 가중**입니다. 사용자 CSV 재생 시 합성 데이터 생성용 잡음·바이어스 파라미터는 적용되지 않습니다.

## 결과 해석

오차 단위 **pp(percentage points)**는 SOC 퍼센트포인트입니다. 예를 들어 기준 50%, 추정 55%이면 +5 pp이며 상대 오차 10%와 구별합니다. 출력 지표는 RMSE, MAE, 최대 절대 오차, 마지막 기준 시점 오차입니다. 수치는 실행 결과에서 계산하며 미리 고정하지 않습니다.

이 예제는 생성기와 추정기가 같은 OCV 곡선을 사용하는 유리한 모델 일치 조건입니다. 실제 LFP의 평탄부, 온도, 열화, 히스테리시스, 전압 완화, 전류센서 바이어스가 휴지 판정에 미치는 영향 때문에 실측에서는 개선이 보장되지 않습니다. 코드의 결과를 실제 SOC 정확도 사양으로 사용하면 안 됩니다. `rest_min_s=300`은 실험 파라미터이며 실제 셀 안정화 시간 기준이 아닙니다.

## 검증과 구현 범위

테스트는 알려진 전류 적산, 바이어스 누적, OCV 보간 역관계, 휴지 지속시간과 1회 보정, 기준 라벨의 추정 비사용, 기준 없는 평가, 난수 재현성, 기본 시나리오, 잘못된 입력을 확인합니다.

직접 구현한 부분은 시나리오 생성·수치 적분·휴지 판정·OCV 보간·오차 평가·CSV 입출력·HTML/SVG 보고서입니다. 단일 온도·정격 용량 모델이며 EKF, 전기화학 모델, 실시간 BMS 연동과 실제 센서 교정은 후속 확장 대상입니다.

## 자동 검증과 Windows 실행 파일

`main`에 push하면 [Linux 시험·데모](https://github.com/muralkong/battery-soc-estimation/actions/workflows/test.yml)와 [Windows EXE 빌드](https://github.com/muralkong/battery-soc-estimation/actions/workflows/windows-exe.yml)가 실행됩니다. Windows 워크플로는 단위시험 → EXE 빌드 → EXE 명령줄 데모 실행을 거칩니다. 실제 성공 여부는 해당 Actions 실행 결과에서 확인합니다.

성공한 Windows 실행의 **Artifacts**에서 `battery-soc-estimation-windows` ZIP을 내려받아 전체를 압축 해제하고 `dist/run_demo_windows.bat`을 실행합니다. 결과물 보관 기간은 14일이며, 소스 실행과 직접 재빌드 방법은 [BUILDING.md](BUILDING.md)에 있습니다.
