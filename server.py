"""SupeRR Selector: data-backed local analytics API and web server."""
from __future__ import annotations
import csv, gzip, json, math, os, pickle, zipfile
from bisect import bisect_left, bisect_right
from collections import defaultdict
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).parent
DATA = ROOT / 'data'
def num(x, d=0):
    try: return float(x) if x not in (None, '') else d
    except (ValueError, TypeError): return d
def flag(x): return str(x).lower() in ('true','1','yes')

BAT_FACTORS=[('pressureSR','Pressure strike rate',16,False),('pressureAverage','Pressure batting average',12,False),('boundaryPct','Boundary percentage',8,False),('dotPct','Dot-ball percentage',8,True),('pressureContribution','Pressure runs contribution',8,False),('chaseSR','Chase performance',12,False),('consistency','Consistency',10,False),('retention','Performance retention',10,False),('awayPressureSR','Away-ground performance',8,False),('pitchAdaptability','Unfavourable-pitch adaptability',8,False)]
BOWL_FACTORS=[('pressureEconomy','Pressure economy rate',16,True),('pressureWicketRate','Pressure wicket rate',16,False),('pressureDotPct','Dot-ball percentage',12,False),('boundaryPrevention','Boundary prevention',8,False),('pressureAverage','Bowling average',8,True),('deathEconomy','Death-over performance',8,True),('consistency','Consistency',8,False),('retention','Performance retention',6,False),('awayPressureEconomy','Away-ground performance',8,True),('pitchAdaptability','Unfavourable-pitch adaptability',10,False)]
FACTOR_FORMULAS={'pressureSR':'Pressure batter runs ÷ pressure balls faced × 100','pressureAverage':'Pressure batter runs ÷ pressure dismissals','boundaryPct':'Batter boundary balls ÷ balls faced × 100','dotPct':'Pressure zero-team-run legal balls ÷ pressure legal balls × 100','pressureContribution':'Player pressure runs ÷ team pressure runs in sampled matches × 100','chaseSR':'Pressure chase batter runs ÷ pressure chase balls faced × 100','consistency':'1 ÷ (1 + coefficient of variation of match pressure strike rates)','retention':'Pressure strike rate ÷ normal strike rate × 100','awayPressureSR':'Unavailable: Cricsheet match metadata does not label home/away/neutral reliably','pitchAdaptability':'Unavailable: no structured pitch-condition reports in the source','pressureEconomy':'Pressure bowler-conceded runs ÷ pressure legal balls × 6','pressureWicketRate':'Pressure wickets credited to bowler ÷ pressure legal balls × 6','pressureDotPct':'Pressure zero-run legal balls ÷ pressure legal balls × 100','boundaryPrevention':'(1 − pressure boundary balls ÷ pressure legal balls) × 100','pressureAverage':'Pressure bowler-conceded runs ÷ pressure wickets credited','deathEconomy':'Pressure overs 16–20 bowler-conceded runs ÷ legal balls × 6','awayPressureEconomy':'Unavailable: Cricsheet match metadata does not label home/away/neutral reliably'}
def factor_formula(metric, kind):
    if metric == 'pressureAverage':
        return 'Pressure batter runs ÷ pressure batter dismissals' if kind == 'batting' else 'Pressure bowler-conceded runs ÷ pressure wickets credited'
    if metric == 'dotPct' and kind == 'batting':
        return 'Pressure zero-team-run legal balls ÷ pressure balls faced × 100'
    return FACTOR_FORMULAS.get(metric, '')
SOURCE_FILES={'ipl':('ipl_json.zip',2022),'t20i':('t20s_json.zip',2022),'bbl':('bbl_json.zip',2022),'sa20':('sat_json.zip',2023),'smat':('sma_json.zip',2022)}
NORMALIZER_VERSION='cricsheet-normalizer-2'
SCORING_VERSION='superr-scoring-3'
def overs_to_balls(value, default=120):
    if value in (None,''): return default
    x=float(value); whole=int(x); fraction=round((x-whole)*10)
    return whole*6+fraction

def load_cricsheet():
    cache_path=DATA/'cricsheet'/'normalized_cache.pkl.gz'
    signature=(NORMALIZER_VERSION,)+tuple((name,(DATA/'cricsheet'/name).stat().st_size) for name,_ in SOURCE_FILES.values())+tuple((name,(DATA/'cricsheet'/name).stat().st_size) for name in ('people.csv','names.csv'))
    if cache_path.exists():
        try:
            with gzip.open(cache_path,'rb') as cache_file: cached_signature,cached=pickle.load(cache_file)
            if cached_signature==signature: return cached
        except (OSError,EOFError,pickle.UnpicklingError,ValueError): pass
    canonical_names={}
    for register in ('people.csv','names.csv'):
        with (DATA/'cricsheet'/register).open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                ident=row.get('identifier',''); name=row.get('name','')
                if ident and name and len(name)>len(canonical_names.get(ident,'')): canonical_names[ident]=name
    comps={}; matches={}; innings=defaultdict(list); player_names={}; player_team={}; comp_groups={}; accepted=defaultdict(int); deliveries=0
    team_ids={}
    def add_team(comp_id,player_id,team):
        key=(comp_id,player_id)
        if key not in player_team: player_team[key]=team
        elif player_team[key]!=team: player_team[key]='Multiple teams'
    def pid(name, people):
        key=people.get(name,name)
        return str(key)
    for group,(filename,min_year) in SOURCE_FILES.items():
        with zipfile.ZipFile(DATA/'cricsheet'/filename) as archive:
            for member in archive.namelist():
                if not member.lower().endswith('.json') or member.lower().startswith(('readme','license')): continue
                try: match=json.loads(archive.read(member))
                except (json.JSONDecodeError, UnicodeDecodeError): continue
                info=match.get('info',{}); dates=info.get('dates') or []; match_date=str(dates[0]) if dates else ''
                try: year=int(match_date[:4])
                except ValueError: continue
                if year<min_year or year>2026 or info.get('gender')!='male': continue
                season=str(info.get('season') or year); event=(info.get('event') or {}).get('name') or group.upper()
                if group=='ipl': comp_name=f'IPL {season}'
                elif group=='bbl': comp_name=f'Big Bash League {season}'
                elif group=='sa20': comp_name=f'SA20 {season}'
                elif group=='smat': comp_name=f'Syed Mushtaq Ali Trophy {season}'
                else: comp_name=f'{event} {season}'
                comp_id=f'{group}|{event}|{season}'
                comps[comp_id]={'comp_id':comp_id,'comp_name':comp_name,'match_format':'T20I' if group=='t20i' else 'T20','season':season,'group':group}
                comp_groups[comp_id]=group
                source_id=match.get('meta',{}).get('data_version','')+':'+Path(member).stem
                mid=f'{group}:{source_id}'
                roster=info.get('players',{}); people=(info.get('registry') or {}).get('people',{})
                teams=info.get('teams',[])
                for team in teams:
                    team_ids.setdefault((comp_id,team),team)
                    for person in roster.get(team,[]):
                        player_id=pid(person,people); player_names[player_id]=canonical_names.get(player_id,person); add_team(comp_id,player_id,team)
                outcome=info.get('outcome') or {}; result=outcome.get('result') or ('won' if outcome.get('winner') else '')
                default_balls=overs_to_balls(info.get('overs'),120)
                matches[mid]={'match_id':mid,'comp_id':comp_id,'match_date':match_date,'venue':info.get('venue',''),'result':result,'first_inn_ball_limit':default_balls,'second_inn_ball_limit':default_balls,'first_inn_penalty':0,'second_inn_pre_penalty':0,'revised_target':0,'home_team_id':'','teams':teams,'source_file':member}
                first_runs=0; innings_number=0
                for inn in match.get('innings',[]):
                    if inn.get('super_over') or inn.get('forfeited'): continue
                    innings_number+=1; inn_key=str(innings_number); target=inn.get('target') or {}
                    limit=overs_to_balls(target.get('overs'),default_balls)
                    penalty=inn.get('penalty_runs') or {}
                    if inn_key=='1': matches[mid]['first_inn_ball_limit']=limit; matches[mid]['first_inn_penalty']=int(num(penalty.get('pre'))+num(penalty.get('post')))
                    elif inn_key=='2':
                        matches[mid]['second_inn_ball_limit']=limit
                        matches[mid]['revised_target']=num(target.get('runs'))
                        matches[mid]['second_inn_pre_penalty']=int(num(penalty.get('pre')))
                    batting_team=inn.get('team',''); bowling_team=next((t for t in teams if t!=batting_team),'')
                    batter_faced_idx=0
                    for over in inn.get('overs',[]):
                        over_no=int(num(over.get('over')))+1
                        for d in over.get('deliveries',[]):
                            batter=d.get('batter',''); bowler=d.get('bowler',''); runs=d.get('runs',{}); extras=d.get('extras',{}) or {}; wickets=d.get('wickets',[]) or []
                            batter_runs=int(num(runs.get('batter'))); total_runs=int(num(runs.get('total')))
                            player_id=pid(batter,people); bowler_id=pid(bowler,people)
                            player_names[player_id]=canonical_names.get(player_id,batter); player_names[bowler_id]=canonical_names.get(bowler_id,bowler)
                            add_team(comp_id,player_id,batting_team); add_team(comp_id,bowler_id,bowling_team)
                            for w in wickets:
                                outname=w.get('player_out',''); outid=pid(outname,people)
                                if outname: player_names[outid]=canonical_names.get(outid,outname); add_team(comp_id,outid,batting_team)
                            kinds=[str(k).lower() for k,v in extras.items() if num(v)>0]
                            wide=num(extras.get('wides'))>0; noball=num(extras.get('noballs'))>0
                            legal=not (wide or noball); faced=not wide
                            dismissal=(wickets[0].get('kind','') if wickets else '').lower()
                            batter_out=any(pid(w.get('player_out',''),people)==player_id and w.get('kind','').lower()!='retired hurt' for w in wickets)
                            bowler_wickets=sum(w.get('kind','').lower() not in ('run out','retired hurt','retired out','obstructing the field','timed out') for w in wickets)
                            boundary=not runs.get('non_boundary',False)
                            row={'match_id':mid,'innings':inn_key,'overid':over_no,'striker_id':player_id,'striker_name':player_names[player_id],'bowler_id':bowler_id,'bowler_name':player_names[bowler_id],'batting_team_id':batting_team,'bowling_team_id':bowling_team,'runs':batter_runs,'total_runs':total_runs,'bowler_conceded_runs':batter_runs+int(num(extras.get('noballs')))+int(num(extras.get('wides'))),'is_legal':legal,'batter_faced':faced,'is_dot':legal and total_runs==0,'is_four':boundary and batter_runs==4,'is_six':boundary and batter_runs==6,'is_wicket':bool(wickets),'wicket_count':len(wickets),'batter_out':batter_out,'bowler_wicket':bowler_wickets>0,'bowler_wicket_count':bowler_wickets,'dismissal_type':dismissal,'extras_type':','.join(kinds)}
                            innings[(mid,inn_key)].append(row); deliveries+=1
                            if inn_key=='1': first_runs+=total_runs
                if matches[mid]['revised_target']<=0 and len(innings.get((mid,'2'),[])): matches[mid]['revised_target']=first_runs+1
                accepted[group]+=1
    result=(comps,matches,innings,player_names,player_team,comp_groups,accepted,deliveries)
    with gzip.open(cache_path,'wb',compresslevel=4) as cache_file: pickle.dump((signature,result),cache_file,protocol=pickle.HIGHEST_PROTOCOL)
    return result

def percentiles(values, inverse=False):
    ordered=sorted(values); n=max(1,len(ordered))
    scores={}
    for v in set(values):
        midrank=(bisect_left(ordered,v)+(bisect_right(ordered,v)-bisect_left(ordered,v))/2)/n*100
        scores[v]=100-midrank if inverse else midrank
    return scores

def build():
    # Group ball aggregates at player/match level; innings and matches without a recognized result are ignored.
    bat=defaultdict(lambda: {'runs':0,'balls':0,'fours':0,'sixes':0,'dots':0,'press_dots':0,'outs':0,'press_runs':0,'press_balls':0,'press_outs':0,'matches':set(),'pressure_matches':set(),'normal_runs':0,'normal_balls':0,'chase_runs':0,'chase_balls':0,'match_runs':defaultdict(int),'match_press_runs':defaultdict(int),'match_press_balls':defaultdict(int),'match_team':{}})
    bowl=defaultdict(lambda: {'runs':0,'balls':0,'wickets':0,'dots':0,'fours':0,'sixes':0,'press_runs':0,'press_balls':0,'press_wickets':0,'press_dots':0,'press_boundaries':0,'death_runs':0,'death_balls':0,'normal_runs':0,'normal_balls':0,'matches':set(),'pressure_matches':set(),'match_runs':defaultdict(int),'match_balls':defaultdict(int),'match_press_runs':defaultdict(int),'match_press_balls':defaultdict(int)})
    team_pressure_runs=defaultdict(int)
    pressure_buckets=defaultdict(lambda: {'balls':0,'runs':0,'wickets':0})
    match_seen=set()
    for (mid,inn),rows in innings.items():
        m=matches[mid]; comp=comps.get(m['comp_id'],{}); fmt=comp.get('match_format','')
        result=(m.get('result') or '').lower()
        if fmt not in ('T20','T20I') or any(term in result for term in ('no result','abandon','cancel')): continue
        ball_limit=int(m.get('second_inn_ball_limit',120) if inn=='2' else m.get('first_inn_ball_limit',120))
        first_total=sum(num(x['total_runs']) for x in innings.get((mid,'1'),[]))+num(m.get('first_inn_penalty'))
        target=num(m.get('revised_target')) or first_total+1
        innings_runs=int(m.get('second_inn_pre_penalty',0) if inn=='2' else 0); legal_balls=0; innings_wickets=0
        home=str(m.get('home_team_id','')); away=str(m.get('away_team_id',''))
        for b in rows:
            compid=m['comp_id']; sid=b['striker_id']; bid=b['bowler_id']
            runs=num(b['runs']); legal=flag(b.get('is_legal'))
            balls_left=max(0,ball_limit-legal_balls); stage=1-balls_left/max(1,ball_limit)
            wk_left=max(0,10-innings_wickets); wicket_pressure=max(0,min(1,1-wk_left/10)); ball_pressure=max(0,min(1,stage))
            if inn=='2':
                needed=max(0,target-innings_runs); rrr=needed*6/max(1,balls_left); crr=innings_runs*6/max(1,legal_balls)
                rate=max(0,min(1,(rrr-6)/12)); closeness=max(0,min(1,1-abs(rrr-crr)/12))
                p=100*(.35*rate+.25*wicket_pressure+.25*ball_pressure+.15*closeness)
            else:
                p=100*(.70*ball_pressure+.30*wicket_pressure)
            category='extreme' if p>=75 else 'high' if p>=50 else 'moderate' if p>=30 else 'low'
            # batter credited runs only; bowler conceded runs exclude byes/leg-byes/penalty.
            conceded=num(b['bowler_conceded_runs']); isout=flag(b.get('batter_out')); bowler_wicket=flag(b.get('bowler_wicket')); batter_faced=flag(b.get('batter_faced'))
            pressure_buckets[category]['balls']+=int(legal); pressure_buckets[category]['runs']+=conceded
            pressure_buckets[category]['wickets']+=int(b['wicket_count'])
            bk=bat[(compid,sid)]; bk['runs']+=runs; bk['balls']+=int(batter_faced); bk['fours']+=int(flag(b['is_four'])); bk['sixes']+=int(flag(b['is_six'])); bk['dots']+=int(flag(b['is_dot'])); bk['outs']+=int(isout); bk['matches'].add(mid); bk['match_runs'][mid]+=runs; bk['match_team'][mid]=b['batting_team_id']
            if p>=50:
                bk['press_runs']+=runs; bk['press_balls']+=int(batter_faced); bk['press_outs']+=int(isout); bk['press_dots']+=int(flag(b['is_dot'])); bk['pressure_matches'].add(mid); bk['match_press_runs'][mid]+=runs; bk['match_press_balls'][mid]+=int(batter_faced); team_pressure_runs[(compid,b['batting_team_id'],mid)]+=runs
                if inn=='2': bk['chase_runs']+=runs; bk['chase_balls']+=int(batter_faced)
            else: bk['normal_runs']+=runs; bk['normal_balls']+=int(batter_faced)
            wk=bowl[(compid,bid)]; isdot=flag(b['is_dot']); boundary=int(flag(b['is_four']))+int(flag(b['is_six']))
            wk['runs']+=conceded; wk['balls']+=int(legal); wk['wickets']+=int(b['bowler_wicket_count']); wk['dots']+=int(isdot); wk['fours']+=int(flag(b['is_four'])); wk['sixes']+=int(flag(b['is_six'])); wk['matches'].add(mid); wk['match_runs'][mid]+=conceded; wk['match_balls'][mid]+=int(legal)
            if p>=50:
                wk['press_runs']+=conceded; wk['press_balls']+=int(legal); wk['press_wickets']+=int(b['bowler_wicket_count']); wk['press_dots']+=int(isdot); wk['press_boundaries']+=boundary; wk['pressure_matches'].add(mid); wk['match_press_runs'][mid]+=conceded; wk['match_press_balls'][mid]+=int(legal)
            else: wk['normal_runs']+=conceded; wk['normal_balls']+=int(legal)
            if int(num(b.get('overid')))>=16 and p>=50: wk['death_runs']+=conceded; wk['death_balls']+=int(legal)
            innings_runs+=num(b['total_runs']); legal_balls+=int(legal); innings_wickets+=int(b['wicket_count'])
    output={}
    comp_categories=defaultdict(list)
    for cid,c in comps.items():
        comp_categories[c['group']].append(cid)
    for key,cids in comp_categories.items():
        br=[]; wr=[]; cset=set(cids)
        for (cid,pid),a in bat.items():
            if cid not in cset: continue
            name=player_names.get(pid,pid); comp=comps[cid]
            sr=100*a['press_runs']/a['press_balls'] if a['press_balls'] else None
            normal_sr=100*a['normal_runs']/a['normal_balls'] if a['normal_balls'] else None
            match_rates=[100*a['match_press_runs'][m]/a['match_press_balls'][m] for m in a['pressure_matches'] if a['match_press_balls'][m]]; mean=sum(match_rates)/max(1,len(match_rates)); stdev=math.sqrt(sum((v-mean)**2 for v in match_rates)/max(1,len(match_rates))); cv=stdev/max(1,mean)
            team_runs=sum(team_pressure_runs.get((cid,a['match_team'].get(m,''),m),0) for m in a['pressure_matches'])
            raw={'pressureSR':sr,'pressureAverage':a['press_runs']/a['press_outs'] if a['press_outs'] else None,'boundaryPct':100*(a['fours']+a['sixes'])/a['balls'] if a['balls'] else None,'dotPct':100*a['press_dots']/a['press_balls'] if a['press_balls'] else None,'pressureContribution':100*a['press_runs']/team_runs if team_runs else None,'chaseSR':100*a['chase_runs']/a['chase_balls'] if a['chase_balls'] else None,'consistency':1/(1+cv) if match_rates else None,'retention':100*sr/normal_sr if sr is not None and normal_sr else None,'awayPressureSR':None,'pitchAdaptability':None}
            br.append({'id':pid,'name':name,'competitionId':cid,'competition':comp['comp_name'],'season':comp['season'],'team':player_team.get((cid,pid),''),'matches':len(a['matches']),'pressureMatches':len(a['pressure_matches']),'runs':int(a['runs']),'pressureSR':round(sr,1) if sr is not None else None,'pressureAverage':round(raw['pressureAverage'],1) if raw['pressureAverage'] is not None else None,'strikeRate':round(100*a['runs']/a['balls'],1) if a['balls'] else 0,'consistency':round(100*raw['consistency'],1) if raw['consistency'] is not None else None,'normalSR':round(normal_sr,1) if normal_sr is not None else None,'rawFactors':raw,'factors':[],'bprs':0})
        for metric,label,weight,inverse in BAT_FACTORS:
            ranks=percentiles([x['rawFactors'][metric] for x in br if x['rawFactors'][metric] is not None],inverse)
            for x in br:
                value=x['rawFactors'][metric]; x['factors'].append({'key':metric,'label':label,'formula':factor_formula(metric,'batting'),'weight':weight,'raw':round(value,2) if value is not None else None,'score':round(ranks[value],1) if value is not None else None,'available':value is not None})
        for x in br:
            available=[f for f in x['factors'] if f['available']]; weight_total=sum(f['weight'] for f in available); confidence=min(1,math.sqrt(x['pressureMatches']/5))
            for f in x['factors']: f['contribution']=round(f['score']*f['weight']/weight_total*confidence,2) if f['available'] and weight_total else None
            x['bprs']=round(sum(f['contribution'] or 0 for f in x['factors']),1)
        for (cid,pid),a in bowl.items():
            if cid not in cset: continue
            comp=comps[cid]; pe=6*a['press_runs']/a['press_balls'] if a['press_balls'] else None; ne=6*a['normal_runs']/a['normal_balls'] if a['normal_balls'] else None
            match_ecos=[6*a['match_press_runs'][m]/a['match_press_balls'][m] for m in a['pressure_matches'] if a['match_press_balls'][m]]; mean=sum(match_ecos)/max(1,len(match_ecos)); stdev=math.sqrt(sum((v-mean)**2 for v in match_ecos)/max(1,len(match_ecos))); cv=stdev/max(.1,mean)
            raw={'pressureEconomy':pe,'pressureWicketRate':6*a['press_wickets']/a['press_balls'] if a['press_balls'] else None,'pressureDotPct':100*a['press_dots']/a['press_balls'] if a['press_balls'] else None,'boundaryPrevention':100*(1-a['press_boundaries']/a['press_balls']) if a['press_balls'] else None,'pressureAverage':a['press_runs']/a['press_wickets'] if a['press_wickets'] else None,'deathEconomy':6*a['death_runs']/a['death_balls'] if a['death_balls'] else None,'consistency':1/(1+cv) if match_ecos else None,'retention':100*ne/pe if ne and pe else None,'awayPressureEconomy':None,'pitchAdaptability':None}
            wr.append({'id':pid,'name':player_names.get(pid,pid),'competitionId':cid,'competition':comp['comp_name'],'season':comp['season'],'team':player_team.get((cid,pid),''),'matches':len(a['matches']),'pressureMatches':len(a['pressure_matches']),'wickets':a['wickets'],'pressureEconomy':round(pe,2) if pe is not None else None,'dotPct':round(100*a['dots']/a['balls'],1) if a['balls'] else 0,'economy':round(6*a['runs']/a['balls'],2) if a['balls'] else 0,'balls':a['balls'],'rawFactors':raw,'factors':[],'bprsB':0})
        for metric,label,weight,inverse in BOWL_FACTORS:
            ranks=percentiles([x['rawFactors'][metric] for x in wr if x['rawFactors'][metric] is not None],inverse)
            for x in wr:
                value=x['rawFactors'][metric]; x['factors'].append({'key':metric,'label':label,'formula':factor_formula(metric,'bowling'),'weight':weight,'raw':round(value,2) if value is not None else None,'score':round(ranks[value],1) if value is not None else None,'available':value is not None})
        for x in wr:
            available=[f for f in x['factors'] if f['available']]; weight_total=sum(f['weight'] for f in available); confidence=min(1,math.sqrt(x['pressureMatches']/5))
            for f in x['factors']: f['contribution']=round(f['score']*f['weight']/weight_total*confidence,2) if f['available'] and weight_total else None
            x['bprsB']=round(sum(f['contribution'] or 0 for f in x['factors']),1)
        output[key]={'title':{'ipl':'IPL Analytics','t20i':'Senior T20 Internationals','bbl':'Big Bash League','sa20':'SA20','smat':'Syed Mushtaq Ali Trophy'}[key], 'competitions':[{'id':c,'name':comps[c]['comp_name'],'season':comps[c]['season']} for c in cids], 'batters':sorted(br,key=lambda x:x['bprs'],reverse=True), 'bowlers':sorted(wr,key=lambda x:x['bprsB'],reverse=True)}
    output['_pressure']={k:v for k,v in pressure_buckets.items()}
    output['_meta']={'matches':len(matches),'deliveries':SOURCE_DELIVERY_COUNT,'players':len(player_names),'sourceMatchCounts':dict(SOURCE_MATCH_COUNTS),'dataNote':'Cricsheet JSON match and ball-by-ball archives; filtered to male T20 records from 2022 onward (SA20 from 2023). The archive is not a complete official score feed.'}
    return output

def load_rankings():
    global comps, matches, innings
    global player_names, player_team, COMP_GROUP
    global SOURCE_MATCH_COUNTS, SOURCE_DELIVERY_COUNT

    cache_path = DATA / 'cricsheet' / 'rankings_cache.json.gz'

    signature = (
        SCORING_VERSION,
        NORMALIZER_VERSION
    ) + tuple(
        (name, (DATA / 'cricsheet' / name).stat().st_size)
        for name, _ in SOURCE_FILES.values()
    ) + tuple(
        (name, (DATA / 'cricsheet' / name).stat().st_size)
        for name in ('people.csv', 'names.csv')
    )

    # First try loading the already-computed rankings.
    if cache_path.exists():
        try:
            with gzip.open(cache_path, 'rt', encoding='utf-8') as f:
                cached = json.load(f)

            if cached.get('signature') == json.loads(json.dumps(signature)):
                print('Loaded rankings from existing cache.')
                return cached['dataset']

        except (OSError, EOFError, KeyError, json.JSONDecodeError):
            print('Rankings cache invalid. Rebuilding analytics.')

    # Only load raw cricket data if rankings cache is missing or invalid.
    print('Loading raw Cricsheet data...')
    (
        comps,
        matches,
        innings,
        player_names,
        player_team,
        COMP_GROUP,
        SOURCE_MATCH_COUNTS,
        SOURCE_DELIVERY_COUNT
    ) = load_cricsheet()

    print('Building player rankings...')
    dataset = build()

    # Save computed rankings.
    with gzip.open(
        cache_path, 'wt',
        encoding='utf-8',
        compresslevel=6
    ) as f:
        json.dump(
            {'signature': signature, 'dataset': dataset},
            f,
            separators=(',', ':')
        )

    print('Rankings cache created successfully.')
    return dataset


DATASET = load_rankings()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw): super().__init__(*a,directory=str(ROOT/'static'),**kw)
    def send_json(self,obj):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=urlparse(self.path).path; q=parse_qs(urlparse(self.path).query)
        if path.startswith('/api/'):
            if path=='/api/tournaments': return self.send_json({k:v['title'] for k,v in DATASET.items() if not k.startswith('_')})
            if path=='/api/methodology': return self.send_json({'pressure':'Chase DMPI = 100 × (0.35R + 0.25W + 0.25B + 0.15C): R=clamp((required rate−6)/12,0,1), W=wickets lost/10, B=1−balls left/innings limit, C=1−clamp(|required rate−current rate|/12,0,1). First innings use 100 × (0.70B+0.30W), with no chase-rate terms. High pressure starts at 50.','battingFactors':[{'name':n,'weight':w,'formula':factor_formula(k,'batting')} for k,n,w,_ in BAT_FACTORS],'bowlingFactors':[{'name':n,'weight':w,'formula':factor_formula(k,'bowling')} for k,n,w,_ in BOWL_FACTORS],'normalization':'Midrank percentile within each competition pool; weighted average of available factor scores; renormalize available weights; multiply by min(1,sqrt(pressure matches/5)).','limitations':'The source does not reliably label home/away/neutral or provide structured pitch reports, so those factors are unavailable and shown as N/A. Cricsheet withholds some matches, including matches involving Afghanistan. Scores are exploratory, not official or validated selection metrics.'})
            if path=='/api/sources': return self.send_json({'provider':'Cricsheet','downloaded':'2026-11-17','license':'Open Data Commons Attribution (ODC-By)','urls':{'match archive':'https://cricsheet.org/matches/','IPL JSON':'https://cricsheet.org/downloads/ipl_json.zip','men and women T20 archive':'https://cricsheet.org/downloads/t20s_json.zip','BBL JSON':'https://cricsheet.org/downloads/bbl_json.zip','SA20 JSON':'https://cricsheet.org/downloads/sat_json.zip','SMAT JSON':'https://cricsheet.org/downloads/sma_json.zip','JSON format guide':'https://cricsheet.org/format/json/','people register':'https://cricsheet.org/register/'},'filteredMatchCounts':DATASET['_meta']['sourceMatchCounts'],'note':'Filtered to male T20 records from 2022 onward; SA20 from 2023. Some matches are withheld by the provider.'})
            if path=='/api/analytics/pressure': return self.send_json(DATASET['_pressure'])
            parts=path.strip('/').split('/')
            if len(parts)>=4 and parts[1]=='tournaments' and parts[2] in DATASET:
                key=parts[2]; ds=DATASET[key]
                if parts[3]=='overview': return self.send_json({'title':ds['title'],'competitions':ds['competitions'],'batters':len(ds['batters']),'bowlers':len(ds['bowlers']),'meta':DATASET['_meta']})
                if parts[3]=='rankings' and len(parts)>4:
                    kind='batters' if parts[4]=='batters' else 'bowlers'; rows=ds[kind]
                    for field in ('season','team','competitionId'):
                        if q.get(field): rows=[x for x in rows if str(x.get(field,''))==q[field][0]]
                    return self.send_json(rows[:100])
            if path.startswith('/api/players/'): 
                pid=path.split('/')[-1]; rows=[x for ds in DATASET.values() if isinstance(ds,dict) for typ in ('batters','bowlers') for x in ds.get(typ,[]) if x['id']==pid]; return self.send_json(rows)
            return self.send_json({'error':'Unknown API route'})
        return super().do_GET()
if __name__ == '__main__':
    port = int(os.environ.get('PORT', '10000'))
    print(f'SupeRR Selector running on port {port}')

    server = ThreadingHTTPServer(('0.0.0.0', port), Handler)
    server.serve_forever()