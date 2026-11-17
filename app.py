"""SOC error experiment: coulomb counting versus rest-voltage correction."""
import argparse
import csv
import json
import math
import random
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

from reporting import cards, chart, page, table


# Synthetic monotonic LFP-like curve; not a manufacturer characterization.
OCV_POINTS=[(0.0,3.00),(10.0,3.22),(20.0,3.27),(80.0,3.32),(90.0,3.38),(100.0,3.50)]


@dataclass
class Scenario:
    capacity_ah: float = 30.0
    sample_interval_s: float = 10.0
    duration_h: float = 8.0
    true_initial_soc_pct: float = 85.0
    estimate_initial_soc_pct: float = 97.0
    current_bias_a: float = .08
    current_noise_std_a: float = .04
    voltage_noise_std_v: float = .0015
    internal_resistance_ohm: float = .012
    rest_current_threshold_a: float = .30
    rest_min_s: float = 300.0
    rest_correction_gain: float = .8
    random_seed: int = 42


@dataclass
class Measurement:
    time_s: float
    current_a: float
    voltage_v: float
    reference_soc_pct: float | None = None
    true_current_a: float | None = None


def validate_config(config):
    for name,value in asdict(config).items():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError(f'{name} must be a finite number')
    for name in ('capacity_ah','sample_interval_s','duration_h','rest_current_threshold_a','rest_min_s'):
        if getattr(config,name)<=0: raise ValueError(f'{name} must be positive')
    for name in ('current_noise_std_a','voltage_noise_std_v','internal_resistance_ohm'):
        if getattr(config,name)<0: raise ValueError(f'{name} must be nonnegative')
    for name in ('true_initial_soc_pct','estimate_initial_soc_pct'):
        if not 0<=getattr(config,name)<=100: raise ValueError(f'{name} must be in [0,100]')
    if not 0<=config.rest_correction_gain<=1: raise ValueError('rest_correction_gain must be in [0,1]')
    if not isinstance(config.random_seed,int): raise ValueError('random_seed must be an integer')
    if config.duration_h>8: raise ValueError('Built-in schedule supports duration_h <= 8; use a custom CSV for longer runs')
    if config.sample_interval_s>config.duration_h*3600: raise ValueError('sample interval is longer than the simulation')
    if config.duration_h*3600/config.sample_interval_s>200000: raise ValueError('Simulation is limited to 200,000 intervals')


def interpolate(value,points):
    if value<=points[0][0]: return points[0][1]
    if value>=points[-1][0]: return points[-1][1]
    for (x0,y0),(x1,y1) in zip(points,points[1:]):
        if x0<=value<=x1: return y0+(value-x0)/(x1-x0)*(y1-y0)
    raise ValueError('Interpolation failed')


def ocv_from_soc(soc_pct): return interpolate(soc_pct,OCV_POINTS)


def soc_from_ocv(voltage): return interpolate(voltage,[(v,s) for s,v in OCV_POINTS])


def scheduled_current(time_s):
    # Positive current charges the cell; negative current discharges it.
    for end,value in [(1800,0),(7200,-3),(9000,0),(12600,2),(18000,-4),(19800,0),(25200,-2),(28801,0)]:
        if time_s<end: return value
    return 0.0


def simulate(config):
    validate_config(config)
    rng=random.Random(config.random_seed)
    duration=config.duration_h*3600
    count=math.ceil(duration/config.sample_interval_s)
    times=[min(index*config.sample_interval_s,duration) for index in range(count+1)]
    rows=[]
    true_soc=config.true_initial_soc_pct
    previous_t=times[0]
    previous_current=scheduled_current(previous_t)
    for time_s in times:
        current=scheduled_current(time_s)
        true_soc+=(previous_current+current)/2*(time_s-previous_t)*100/(3600*config.capacity_ah)
        if not -1e-9<=true_soc<=100+1e-9:
            raise ValueError('Synthetic schedule reaches a physical SOC boundary; increase capacity or change initial SOC/duration')
        voltage=ocv_from_soc(true_soc)+current*config.internal_resistance_ohm+rng.gauss(0,config.voltage_noise_std_v)
        measured_current=current+config.current_bias_a+rng.gauss(0,config.current_noise_std_a)
        rows.append(Measurement(time_s,measured_current,voltage,true_soc,current))
        previous_t,previous_current=time_s,current
    return rows


def validate_measurements(rows):
    if len(rows)<2: raise ValueError('At least two measurements are required')
    previous=-1.0
    for row in rows:
        for name in ('time_s','current_a','voltage_v','reference_soc_pct','true_current_a'):
            value=getattr(row,name)
            if value is not None and not math.isfinite(value): raise ValueError(f'{name} must be finite')
        if row.time_s<0 or row.time_s<=previous: raise ValueError('time_s must be nonnegative and strictly increasing')
        if row.voltage_v<=0: raise ValueError('voltage_v must be positive')
        if row.reference_soc_pct is not None and not 0<=row.reference_soc_pct<=100: raise ValueError('reference_soc_pct must be in [0,100]')
        previous=row.time_s


def read_measurements(path):
    rows=[]
    with Path(path).open(newline='',encoding='utf-8-sig') as handle:
        reader=csv.DictReader(handle)
        if not {'time_s','current_a','voltage_v'}.issubset(reader.fieldnames or []):
            raise ValueError('CSV needs time_s,current_a,voltage_v; optional reference_soc_pct,true_current_a')
        for line,row in enumerate(reader,2):
            try:
                ref=float(row['reference_soc_pct']) if row.get('reference_soc_pct','').strip() else None
                true_current=float(row['true_current_a']) if row.get('true_current_a','').strip() else None
                rows.append(Measurement(float(row['time_s']),float(row['current_a']),float(row['voltage_v']),ref,true_current))
            except (TypeError,ValueError,KeyError) as exc: raise ValueError(f'Invalid CSV row {line}') from exc
    validate_measurements(rows)
    return rows


def estimate(rows,config):
    """Estimator consumes measured current/voltage only, never the reference SOC."""
    validate_config(config)
    validate_measurements(rows)
    raw=config.estimate_initial_soc_pct
    corrected=raw
    voltage_window=deque()
    elapsed_rest=0.0
    already_corrected=False
    results=[]
    for index,row in enumerate(rows):
        dt=0 if index==0 else row.time_s-rows[index-1].time_s
        if index:
            increment=(rows[index-1].current_a+row.current_a)/2*dt*100/(3600*config.capacity_ah)
            raw=min(100,max(0,raw+increment))
            corrected=min(100,max(0,corrected+increment))
        is_rest=abs(row.current_a)<=config.rest_current_threshold_a
        anchor=None
        corrected_now=False
        if is_rest:
            if index and abs(rows[index-1].current_a)<=config.rest_current_threshold_a: elapsed_rest+=dt
            else: elapsed_rest=0
            voltage_window.append((row.time_s,row.voltage_v))
            while voltage_window and row.time_s-voltage_window[0][0]>config.rest_min_s:
                voltage_window.popleft()
            if elapsed_rest>=config.rest_min_s and not already_corrected:
                average_voltage=sum(v for _,v in voltage_window)/len(voltage_window)
                anchor=soc_from_ocv(average_voltage)
                corrected=(1-config.rest_correction_gain)*corrected+config.rest_correction_gain*anchor
                already_corrected=True
                corrected_now=True
        else:
            elapsed_rest=0.0
            already_corrected=False
            voltage_window.clear()
        # Reference columns are copied only after the estimates have been updated.
        ref=row.reference_soc_pct
        results.append(dict(time_s=row.time_s,current_a=row.current_a,voltage_v=row.voltage_v,
                            reference_soc_pct=ref,coulomb_soc_pct=raw,corrected_soc_pct=corrected,
                            coulomb_error_pp=None if ref is None else raw-ref,
                            corrected_error_pp=None if ref is None else corrected-ref,
                            rest_elapsed_s=elapsed_rest,correction_applied=corrected_now,ocv_anchor_pct=anchor))
    return results


def summarize(results):
    summary={'sample_count':len(results),'reference_sample_count':sum(r['reference_soc_pct'] is not None for r in results),
             'correction_events':sum(r['correction_applied'] for r in results),
             'error_unit':'SOC percentage points (pp); not relative percent',
             'metrics':{}}
    for name in ('coulomb','corrected'):
        errors=[r[name+'_error_pp'] for r in results if r[name+'_error_pp'] is not None]
        summary['metrics'][name]=None if not errors else dict(
            rmse_pp=math.sqrt(sum(e*e for e in errors)/len(errors)),
            mae_pp=sum(abs(e) for e in errors)/len(errors),
            max_absolute_error_pp=max(abs(e) for e in errors),
            final_reference_error_pp=errors[-1])
    return summary


def write_csv(path,rows):
    with Path(path).open('w',newline='',encoding='utf-8-sig') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)


def make_report(config,results,summary,data_kind):
    metrics=summary['metrics']
    def rmse(name): return f'{metrics[name]["rmse_pp"]:.3f} pp' if metrics[name] else 'N/A'
    scope='합성 전류·전압·SOC로 만든 모델 일치 시연입니다. 실제 LFP 정확도나 실측 성능을 뜻하지 않습니다.' if data_kind=='synthetic_demo' else '사용자 CSV 입력입니다. 기준 SOC가 제공된 행에 대해서만 오차를 계산합니다.'
    content='<div class="callout"><strong>'+scope+'</strong><br>전류 부호: 양수는 충전, 음수는 방전. SOC 추정기는 측정 전류와 전압만 사용하며 기준 SOC는 평가에만 사용합니다.</div>'
    content+=cards([('Coulomb RMSE',rmse('coulomb'),'initial error + sensor bias/noise'),('Rest-corrected RMSE',rmse('corrected'),'same current input + OCV anchor'),('Rest corrections',str(summary['correction_events']),f'once per qualifying rest ≥ {config.rest_min_s:g} s'),('Samples',str(summary['sample_count']),f'{summary["reference_sample_count"]} reference labels')])
    series=[]
    refs=[(r['time_s']/3600,r['reference_soc_pct']) for r in results if r['reference_soc_pct'] is not None]
    if refs: series.append(('Reference',refs))
    series.extend([(label,[(r['time_s']/3600,r[key]) for r in results]) for label,key in [('Coulomb counting','coulomb_soc_pct'),('Rest OCV corrected','corrected_soc_pct')]])
    content+=chart(series,'SOC trajectories','Time (h)','SOC (%)',y_bounds=(0,100))
    if refs:
        content+=chart([(label,[(r['time_s']/3600,r[key]) for r in results if r[key] is not None]) for label,key in [('Coulomb error','coulomb_error_pp'),('Corrected error','corrected_error_pp')]],'Estimation error','Time (h)','Error (percentage points)')
    content+=chart([('Measured current',[(r['time_s']/3600,r['current_a']) for r in results])],'Measured current profile','Time (h)','Current (A)')
    metric_rows=[]
    for name,label in [('coulomb','Coulomb counting'),('corrected','Rest OCV corrected')]:
        m=metrics[name]
        metric_rows.append([label]+([f'{m[key]:.5f}' for key in ['rmse_pp','mae_pp','max_absolute_error_pp','final_reference_error_pp']] if m else ['N/A']*4))
    content+='<section class="panel"><h2>Error metrics (equal weight per reference sample)</h2>'+table(['Estimator','RMSE pp','MAE pp','Max abs. pp','Last reference error pp'],metric_rows)+'</section>'
    events=[r for r in results if r['correction_applied']]
    content+='<section class="panel"><h2>Rest correction events</h2>'+table(['Time h','Rest duration s','OCV anchor %','Corrected SOC %'],[(f'{r["time_s"]/3600:.4f}',f'{r["rest_elapsed_s"]:.1f}',f'{r["ocv_anchor_pct"]:.3f}',f'{r["corrected_soc_pct"]:.3f}') for r in events])+'</section>'
    content+='<section class="panel"><h2>Reproducible configuration</h2>'+table(['Parameter','Value'],asdict(config).items())+'</section>'
    content+='<section class="panel"><h2>Interpretation and limits</h2><p>단순 전류 적산은 초기값과 측정 바이어스를 그대로 누적합니다. 비교 방식은 충분히 낮은 전류가 지속될 때 평균 전압을 예제 OCV 곡선에 대입하고 설정한 비율로 SOC를 보정합니다. EKF나 학습 모델은 아닙니다.</p><p>예제는 생성기와 추정기가 같은 OCV 곡선을 사용하므로 유리한 조건입니다. 실제 셀의 온도·열화·히스테리시스·완화 시간과 OCV 평탄부 오차는 반영하지 않았습니다. 보정이 항상 성능을 개선한다고 가정하지 않습니다.</p><p>오차 단위 pp는 SOC 퍼센트포인트입니다. 기준 SOC를 모르는 실제 로그에는 RMSE를 만들지 않습니다. 불규칙한 샘플 간격에서 표의 RMSE는 시간 가중이 아닌 샘플 가중 값입니다.</p></section>'
    return page('Battery SOC Estimation Lab','전류 적산의 초기값·센서 오차와 휴지 구간 전압 보정의 효과를 재현하는 수치 실험.',content)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo',action='store_true')
    parser.add_argument('--input',type=Path,help='CSV with time_s,current_a,voltage_v and optional reference_soc_pct')
    parser.add_argument('--config',type=Path,help='Scenario JSON')
    parser.add_argument('--output',type=Path,default=Path('output'))
    parser.add_argument('--current-bias-a',type=float,help='Synthetic sensor bias override')
    parser.add_argument('--initial-estimate-pct',type=float)
    args=parser.parse_args()
    if args.demo and args.input: parser.error('Choose --demo or --input, not both')
    if args.input and args.current_bias_a is not None: parser.error('--current-bias-a changes synthetic inputs only; do not combine with --input')
    try:
        raw=json.loads(args.config.read_text(encoding='utf-8-sig')) if args.config else {}
        if args.current_bias_a is not None: raw['current_bias_a']=args.current_bias_a
        if args.initial_estimate_pct is not None: raw['estimate_initial_soc_pct']=args.initial_estimate_pct
        config=Scenario(**raw)
        rows=read_measurements(args.input) if args.input else simulate(config)
        results=estimate(rows,config)
        summary=summarize(results)
        summary['schema_version']=1
        summary['data_kind']='user_csv' if args.input else 'synthetic_demo'
        summary['configuration']=asdict(config)
        summary['ocv_model']='piecewise linear synthetic LFP-like OCV; generation and correction share the same model'
        summary['ocv_points_soc_pct_voltage_v']=OCV_POINTS
        args.output.mkdir(parents=True,exist_ok=True)
        write_csv(args.output/'input_trace.csv',[asdict(row) for row in rows])
        write_csv(args.output/'estimates.csv',results)
        (args.output/'metrics.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        (args.output/'report.html').write_text(make_report(config,results,summary,summary['data_kind']),encoding='utf-8')
        print(f'Samples: {len(rows)} | correction events: {summary["correction_events"]}')
        for label,value in summary['metrics'].items():
            print(f'{label}: RMSE={value["rmse_pp"]:.4f} pp' if value else f'{label}: reference unavailable')
        print(f'Report: {(args.output/"report.html").resolve()}')
        return 0
    except (TypeError,ValueError,OSError) as exc: parser.error(str(exc))


if __name__=='__main__': raise SystemExit(main())
