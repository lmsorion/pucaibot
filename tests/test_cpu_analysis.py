"""作者：连茂森（AI）。CPU突变与稳定基线的合成回归，不读取真实日志。"""
from datetime import datetime,timedelta
import json
from pathlib import Path

import pytest
from pucaibot.services.agent.cpu_analysis import analyze_cpu_logs

BASE=datetime(2026,10,28,15,0,0)


def top(at,idle=80,processes=None,*,outer=None,us=None,sy=15,wa=0):
    outer=outer or at
    lines=[outer.strftime('%Y-%m-%d %H:%M:%S'),
           'top - '+at.strftime('%H:%M:%S')+' up 82 days, load average: 20.0, 21.0, 22.0',
           'Tasks: 1800 total, 8 running',
           '%%Cpu(s): %.1f us, %.1f sy, 0.0 ni, %.1f id, %.1f wa, 1.0 hi, 1.0 si, 0.0 st'%((100-idle-sy-wa) if us is None else us,sy,idle,wa),
           '    PID USER PR NI VIRT RES SHR S %CPU %MEM TIME+ COMMAND']
    for pid,cpu,command in processes or [(100,40,'/opt/service/bin/mpuc_rtlib')]:
        lines.append('%d root 20 0 1234 1234 12 S %.1f 0.1 1:00.00 %s --secret-arg=not-for-output'%(pid,cpu,command))
    return '\n'.join(lines)+'\n'


def logs(tmp_path,content,*,memory=None,vmstat=None,cpu_count=None):
    manifest=[]
    for name,text in [('top40Process_20261028_150000.log',content),('top40Processbymen_20261028_150000.log',memory),('vmstat_20261028_150000.log',vmstat)]:
        if text is None:continue
        file='log_%d.log'%len(manifest)
        (tmp_path/file).write_text(text,encoding='utf-8')
        manifest.append({'file':file,'name':name,'lines':len(text.splitlines())})
    (tmp_path/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    return analyze_cpu_logs(tmp_path,cpu_count=cpu_count)


def test_stable_40_percent_process_is_not_anomaly(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=80,processes=[(100,40+(i%3-1),'/bin/mpuc_rtlib')]) for i in range(12))
    result=logs(tmp_path,content,cpu_count=40)
    assert result['sample_count']==12
    assert result['idle_drop_events']==[] and result['process_cpu_spikes']==[]
    process=result['process_observed_baselines'][0]
    assert process['classification']=='stable_observed_load'
    assert process['median_cpu_pct']==40
    assert process['equivalent_cores_at_median']==.4
    assert process['machine_cpu_pct_at_median']==1
    assert not process['anomaly_from_rank_alone']


def test_idle_drop_process_jump_and_observed_recovery(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=80 if i!=5 else 20,
      processes=[(100,40,'/bin/mpuc_rtlib'),(200,500 if i==5 else 5,'/bin/spiking')]) for i in range(9))
    result=logs(tmp_path,content,cpu_count=40)
    event=result['idle_drop_events'][0]
    assert event['time']=='2026-10-28 15:00:25'
    assert event['idle_before_pct']==80 and event['idle_pct']==20
    assert event['idle_adjacent_delta_pp']==-60
    assert event['idle_baseline_delta_pp']==-60
    assert event['baseline_samples']==5
    assert event['process_spikes'][0]['pid']==200
    assert event['process_spikes'][0]['cpu_pct']==500
    assert event['process_spikes'][0]['machine_cpu_pct']==12.5
    assert event['recovery']['time']=='2026-10-28 15:00:30'
    assert event['recovery']['observed_seconds_after_drop']==5
    assert not event['recovery']['continuous_duration_confirmed']
    assert len(event['following_samples'])==2
    assert event['evidence']==['log_0.log:32','log_0.log:39']
    assert all('secret' not in item['command'] for item in result['process_cpu_spikes'])


def test_first_observed_high_pid_is_not_claimed_to_rise_from_zero(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),processes=[(100,40,'/bin/steady')]+([(900,600,'/bin/new')] if i==5 else [])) for i in range(8))
    result=logs(tmp_path,content)
    event=next(x for x in result['process_cpu_spikes'] if x['pid']==900)
    assert event['classification']=='newly_observed_high_cpu'
    assert event['baseline_median_cpu_pct'] is None
    assert event['previous_cpu_pct'] is None and event['previous_delta_pp'] is None
    assert event['machine_cpu_pct'] is None
    assert event['equivalent_cores']==6


def test_pid_missing_from_top_is_not_zero_and_gap_breaks_baseline(tmp_path):
    samples=[top(BASE+timedelta(seconds=i*5),processes=[(100,40,'/bin/steady'),(200,5,'/bin/transient')]) for i in range(4)]
    samples+=[top(BASE+timedelta(seconds=20),processes=[(100,40,'/bin/steady')]),
              top(BASE+timedelta(seconds=25),processes=[(100,40,'/bin/steady'),(200,300,'/bin/transient')]),
              top(BASE+timedelta(seconds=100),processes=[(100,40,'/bin/steady'),(200,500,'/bin/transient')])]
    result=logs(tmp_path,''.join(samples))
    events=[x for x in result['process_cpu_spikes'] if x['pid']==200]
    assert events[0]['previous_time']=='2026-10-28 15:00:15'
    assert events[0]['previous_cpu_pct']==5 and events[0]['previous_delta_pp']==295
    assert events[1]['classification']=='newly_observed_high_cpu'
    assert events[1]['previous_cpu_pct'] is None


def test_memory_sorted_file_does_not_duplicate_same_time_cpu_samples(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=80) for i in range(6))
    memory=''.join(top(BASE+timedelta(seconds=i*5),idle=1,processes=[(500,900,'/bin/memory-sort-only')]) for i in range(6))
    result=logs(tmp_path,content,memory=memory)
    assert result['sample_count']==6 and result['idle_pct']['min']==80
    assert not result['process_cpu_spikes']


def test_core_count_is_detected_from_header_not_guessed(tmp_path):
    content='Linux 5.14 host _x86_64_ (40 CPU)\n'+''.join(top(BASE+timedelta(seconds=i*5)) for i in range(4))
    result=logs(tmp_path,content)
    assert result['cpu_count']==40
    assert result['process_observed_baselines'][0]['machine_cpu_pct_at_median']==1


def test_vmstat_correlates_switches_and_original_evidence(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=20 if i==5 else 80,processes=[(200,500 if i==5 else 5,'/bin/spike')]) for i in range(8))
    vm='--procs-- memory swap io system cpu timestamp\n'
    for i in range(8):
        numbers=[10,0,0,1000,100,1000,0,0,0,10,200000,600000 if i==5 else 300000,20,20,20 if i==5 else 60,0,0]
        vm+=' '.join(map(str,numbers))+' '+(BASE+timedelta(seconds=i*5)).strftime('%Y-%m-%d %H:%M:%S')+'\n'
    result=logs(tmp_path,content,vmstat=vm)
    event=result['idle_drop_events'][0]
    assert event['vmstat_nearby']['context_switches_per_sec']==600000
    assert event['vmstat_nearby']['evidence']=='log_1.log:7'
    vm_event=result['vmstat']['idle_drop_events'][0]
    assert vm_event['context_switches_delta_per_sec']==300000
    assert vm_event['evidence']=='log_1.log:7'


def test_actual_top_clock_delays_and_sampling_gap_are_not_cross_compared(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=80) for i in range(4))
    content+=top(BASE+timedelta(seconds=120),outer=BASE+timedelta(seconds=33),idle=1,processes=[(100,800,'/bin/steady')])
    result=logs(tmp_path,content)
    assert result['idle_drop_events']==[]
    assert result['sampling_quality']['largest_gap_seconds']==105
    assert result['sampling_quality']['max_top_clock_delay_seconds']==87
    assert result['process_cpu_spikes'][0]['classification']=='newly_observed_high_cpu'


def test_requested_window_uses_prior_samples_only_for_baseline(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),idle=20 if i==5 else 80) for i in range(9))
    logs(tmp_path,content)
    result=analyze_cpu_logs(tmp_path,start_time='2026-10-28 15:00:25',end_time='2026-10-28 15:00:30')
    assert result['sample_count']==2
    assert result['idle_drop_events'][0]['baseline_samples']==5
    assert result['observed_start']=='2026-10-28 15:00:25'


def test_malformed_headers_and_non_numeric_process_rows_are_skipped(tmp_path):
    content='not a timestamp\ntop - invalid\n2026-10-28 15:00:00\ntop - 15:00:00 up 1 day\n%Cpu(s): not numbers\n'
    content+=''.join(top(BASE+timedelta(seconds=i*5))+' PID USER %CPU COMMAND\n x root nan ignored\n' for i in range(1,5))
    result=logs(tmp_path,content)
    assert result['sample_count']==4
    assert result['errors']==[]


def test_manifest_cannot_escape_input_directory(tmp_path):
    (tmp_path/'manifest.json').write_text(json.dumps([{'file':'../outside.log','name':'outside'}]))
    result=analyze_cpu_logs(tmp_path)
    assert result['sample_count']==0
    assert result['errors'] and 'direct child' in result['errors'][0]['error']


def test_lower_cpu_not_flagged_merely_for_being_top_ranked(tmp_path):
    content=''.join(top(BASE+timedelta(seconds=i*5),processes=[(1,40,'/bin/mpuc_rtlib'),(2,20,'/bin/other')]) for i in range(8))
    result=logs(tmp_path,content,cpu_count=40)
    assert result['idle_drop_events']==[] and result['process_cpu_spikes']==[]
    assert all(not x['anomaly_from_rank_alone'] for x in result['process_observed_baselines'])


@pytest.mark.parametrize('maximum',[0,True,51,'10'])
def test_event_limit_is_validated(tmp_path,maximum):
    with pytest.raises(ValueError):analyze_cpu_logs(tmp_path,max_events=maximum)


def test_many_new_rabbit_pids_cannot_hide_comparable_process_jumps(tmp_path):
    content=[]
    for index in range(90):
        rabbit=[(10000+index,900+index%3*100,'/bin/rabbitmqctl')] if index%2 else []
        processes=[(1,40,'/bin/mpuc_rtlib'),(2,400 if index==31 else 5,'/bin/prometheus'),
                   (3,507 if index==65 else 100,'/bin/pucgis')]+rabbit
        content.append(top(BASE+timedelta(seconds=index*5),idle=25 if index%2 else 80,processes=processes))
    result=logs(tmp_path,''.join(content),cpu_count=40)
    commands={item['command'] for item in result['process_cpu_spikes']}
    assert {'/bin/prometheus','/bin/pucgis','/bin/rabbitmqctl'}<=commands
    assert sum(item['command']=='/bin/rabbitmqctl' for item in result['process_cpu_spikes'])<=2
    assert next(item for item in result['repeated_spike_commands'] if item['command']=='/bin/rabbitmqctl')['events']>20
    assert len(result['idle_drop_events'])>=6
    assert len(json.dumps(result,ensure_ascii=False))<22000


def test_summary_compaction_preserves_distinct_comparable_pids_and_timeline(tmp_path):
    content=[]
    for index in range(120):
        processes=[(pid,400+pid if index==15+pid*5 else 10,'/bin/process'+str(pid)) for pid in range(1,9)]
        if index%2:processes.append((50000+index,1500,'/bin/rabbitmqctl'))
        content.append(top(BASE+timedelta(seconds=index*5),idle=20 if index%2 else 80,processes=processes))
    result=logs(tmp_path,''.join(content),cpu_count=40)
    comparable={item['command'] for item in result['process_cpu_spikes'] if item['classification']=='observed_cpu_jump'}
    assert len(comparable)>=6
    assert len(result['idle_drop_events'])>=6
    assert len(json.dumps(result,ensure_ascii=False))<22000
