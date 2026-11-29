#!/usr/bin/env python3
"""Backtest HO Daily: S5 originale EMA8 vs differenziale PMO senza EMA8.
Non esegue ordini. Preferisce serie roll-adjusted; Yahoo non adjusted = PRELIMINARE.
"""
import datetime as dt, io, json, re, urllib.parse
from pathlib import Path
import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup

START="2021-11-18"
END="2026-11-27"
SIZE=6300  # 150 barili equivalenti * 42 galloni/barile
OUT=Path("docs");OUT.mkdir(exist_ok=True)
session=requests.Session()
session.headers.update({"User-Agent":"Mozilla/5.0 (compatible; QuantResearch/1.0)","Accept":"text/html,text/csv,application/json,*/*"})

def parse_csv(body):
    try:
        z=pd.read_csv(io.BytesIO(body))
        z.columns=[c.lower().strip() for c in z.columns]
        if all(c in z for c in ["date","open","high","low","close"]) and len(z)>1100:
            return z
    except Exception: pass
    return None

def get_data():
    debug={"checks":[]}
    url="https://trading-commodity.com/download/ho/"
    try:
        response=session.get(url,timeout=25)
        soup=BeautifulSoup(response.text,"html.parser")
        links=[{"text":a.get_text(" ",strip=True)[:70],"href":a.get("href"),
                "download":a.get("download")} for a in soup.find_all("a") if a.get("href")]
        forms=[]
        for f in soup.find_all("form"):
            forms.append({"action":f.get("action"),"method":f.get("method"),
                "text":f.get_text(" ",strip=True)[:160],
                "inputs":[{"name":x.get("name"),"value":x.get("value")} for x in f.find_all("input")],
                "buttons":[{"text":b.get_text(" ",strip=True),"name":b.get("name"),"value":b.get("value")} for b in f.find_all("button")]})
        js_tag=soup.find("script",src=lambda x:x and "dl_static.js" in x)
        if js_tag:
            js_url=urllib.parse.urljoin(url,js_tag.get("src"))
            try:
                js_response=session.get(js_url,timeout=20)
                debug["download_js"]={"url":js_url,"http":js_response.status_code,"body":js_response.text[:24000]}
            except Exception as ex:
                debug["download_js"]={"url":js_url,"error":str(ex)}
        try:
            pwr=session.get(urllib.parse.urljoin(url,"/assets/js/dlpow.js"),timeout=20)
            tick=session.get(urllib.parse.urljoin(url,"/api/dl/ticket"),
              params={"kind":"daily","id":"HO","adj":"1"},timeout=20)
            debug["pow_js"]={"http":pwr.status_code,"body":pwr.text[:16000]}
            debug["first_ticket"]={"http":tick.status_code,"body":tick.text[:1000]}
        except Exception as ex:
            debug["pow_error"]=str(ex)
        # Normal browser download: ask the site's ticket endpoint once, solve
        # its published small puzzle, and fetch the generated CSV. Fair-use: one file.
        try:
            import hashlib
            original_headers=dict(session.headers)
            session.headers.update({"Referer":url,"Origin":"https://trading-commodity.com",
                "Sec-Fetch-Site":"same-origin","Sec-Fetch-Mode":"cors"})
            tkurl=urllib.parse.urljoin(url,"/api/dl/ticket")
            params={"kind":"daily","id":"HO","adj":"1"}
            tk=session.get(tkurl,params=params,timeout=30)
            debug["ticket_from_page"]={"http":tk.status_code,"body":tk.text[:1000]}
            if tk.ok:
                t=tk.json()
                if t.get("pow"):
                    c=t["pow"]["c"];bits=int(t["pow"]["bits"])
                    random_part=str(c).split(".")[2]
                    n=None
                    for i in range(5000000):
                        h=hashlib.sha256((random_part+":"+str(i)).encode()).digest()
                        if (int.from_bytes(h[:4],"big") >> (32-bits))==0:
                            n=i;break
                    if n is None:raise RuntimeError("PoW budget exceeded")
                    tk=session.get(tkurl,params={**params,"c":c,"n":str(n)},timeout=35)
                    debug["solved_ticket"]={"http":tk.status_code,"body":tk.text[:500],"nonce":n,"bits":bits}
                    tk.raise_for_status()
                    t=tk.json()
                if t.get("url"):
                    dlurl=urllib.parse.urljoin(url,"/"+t["url"].lstrip("/"))
                    resp=session.get(dlurl,timeout=60)
                    parsed=parse_csv(resp.content)
                    debug["download_attempt"]={"http":resp.status_code,"bytes":len(resp.content),
                       "url":dlurl.split("?")[0],"csv_ok":parsed is not None,
                       "head":resp.text[:150] if parsed is None else "CSV"}
                    if parsed is not None:
                        # Secondo download in modo conforme ai limiti del sito:
                        # raw stesso provider per costruire un ROC proporzionale
                        # senza falsi salti da rollover. Non pubblichiamo il CSV.
                        try:
                            rp={"kind":"daily","id":"HO","adj":"0"}
                            t0=session.get(tkurl,params=rp,timeout=25)
                            t0.raise_for_status()
                            rawticket=t0.json()
                            if rawticket.get("pow"):
                                c0=rawticket["pow"]["c"];b0=int(rawticket["pow"]["bits"])
                                rand0=str(c0).split(".")[2]
                                n0=None
                                for i in range(10000000):
                                    hv=hashlib.sha256((rand0+":"+str(i)).encode()).digest()
                                    if int.from_bytes(hv[:4],"big") >> (32-b0)==0:
                                        n0=i;break
                                if n0 is None:raise RuntimeError("Budget PoW raw exceeded")
                                resp0=session.get(tkurl,params={**rp,"c":c0,"n":str(n0)},timeout=25)
                                resp0.raise_for_status();rawticket=resp0.json()
                            if rawticket.get("url"):
                                u0=urllib.parse.urljoin(url,"/"+rawticket["url"].lstrip("/"))
                                rawresp=session.get(u0,timeout=60)
                                rawresp.raise_for_status()
                                raw=parse_csv(rawresp.content)
                                if raw is not None:
                                    raw.to_csv("/tmp/HO_raw_only_during_run.csv",index=False)
                                    debug["raw_download"]={"ok":True,"rows":len(raw),"bytes":len(rawresp.content),"source":"same provider raw daily"}
                                else:debug["raw_download"]={"ok":False,"http":rawresp.status_code,"bytes":len(rawresp.content)}
                            else:debug["raw_download"]={"ticket":str(rawticket)[:250]}
                        except Exception as ex:
                            debug["raw_download"]={"error":str(ex)[:250]}
                        return parsed,{"provider":"Trading-Commodity","url":url,
                         "roll_adjusted":True,"download":"ticketed; adjusted + raw if available"},debug
            session.headers.clear();session.headers.update(original_headers)
        except Exception as ex:
            debug["ticket_error"]=str(ex)[:300]
        debug["checks"].append({"source":"trading-commodity.com","http":response.status_code,
          "content_type":response.headers.get("Content-Type"),"length":len(response.content),
          "links_candidates":[x for x in links if any(q in str(x).lower() for q in ("csv","download","adjust","daily"))][:40],
          "forms":forms[:12],
          "html_head":response.text[:24000]})
        # Prefer an explicitly roll-adjusted CSV link or form.
        candidates=[urllib.parse.urljoin(url,a["href"]) for a in links if a["href"] and
          (".csv" in a["href"].lower() or "daily" in a["href"].lower() and "download" in a["href"].lower())]
        candidates=sorted(candidates,key=lambda u:("roll" not in u.lower(),"ho" not in u.lower()))
        for target in candidates[:3]:
            try:
                if target==url:continue
                rr=session.get(target,timeout=35)
                d=parse_csv(rr.content)
                debug["checks"].append({"source":target,"http":rr.status_code,"bytes":len(rr.content),"csv_ok":d is not None})
                if d is not None and "roll" in target.lower():
                    return d,{"provider":"Trading-Commodity","url":target,"roll_adjusted":True},debug
            except Exception as e: debug["checks"].append({"source":target,"error":str(e)[:220]})
        # HTML forms: submit the first containing explicit "roll-adjusted".
        for f in soup.find_all("form"):
            if "roll-adjusted" not in str(f).lower() and "roll adjusted" not in str(f).lower():continue
            action=urllib.parse.urljoin(url,f.get("action") or url)
            vals={e.get("name"):e.get("value","") for e in f.select("input[name]")}
            for b in f.find_all("button"):
                if "roll" in b.get_text(" ",strip=True).lower() and b.get("name"):
                    vals[b["name"]]=b.get("value","")
            try:
                method=f.get("method","get").lower()
                rr=(session.post(action,data=vals,timeout=35) if method=="post"
                    else session.get(action,params=vals,timeout=35))
                d=parse_csv(rr.content)
                debug["checks"].append({"source":action,"method":method,"http":rr.status_code,"bytes":len(rr.content),"csv_ok":d is not None})
                if d is not None:return d,{"provider":"Trading-Commodity","url":action,"roll_adjusted":True},debug
            except Exception as e:debug["checks"].append({"source":action,"error":str(e)[:220]})
    except Exception as e:debug["checks"].append({"source":url,"error":str(e)[:300]})
    # Fallback: Yahoo front-month, NOT roll-adjusted.
    ticker="HO=F"
    for host in ["query1.finance.yahoo.com","query2.finance.yahoo.com"]:
        u="https://"+host+"/v8/finance/chart/HO%3DF"
        try:
            rr=session.get(u,params={"range":"10y","interval":"1d"},timeout=35)
            rr.raise_for_status()
            obj=rr.json()["chart"]["result"][0]
            q=obj["indicators"]["quote"][0];tz=obj["meta"].get("exchangeTimezoneName","America/New_York")
            from zoneinfo import ZoneInfo
            dates=[dt.datetime.fromtimestamp(t,ZoneInfo(tz)).date().isoformat() for t in obj["timestamp"]]
            z=pd.DataFrame({"date":dates,**{k:q[k] for k in ["open","high","low","close"]}})
            z=z.dropna(subset=["date","open","high","low","close"])
            if len(z)>=1250:
                debug["checks"].append({"source":u,"http":rr.status_code,"rows":len(z),"source_ok":True})
                return z,{"provider":"Yahoo Finance","url":u,"roll_adjusted":False,"ticker":"HO=F"},debug
            debug["checks"].append({"source":u,"rows":len(z),"too_few":True})
        except Exception as e:debug["checks"].append({"source":u,"error":str(e)[:220]})
    raise RuntimeError("Nessuna fonte HO utile accessibile; consultare source_debug")

def calculate(data, source, ratio_pmo=True):
    df=data.copy()
    df.columns=[str(c).lower().strip() for c in df.columns]
    df.date=pd.to_datetime(df.date,errors="coerce")
    for k in ["open","high","low","close"]:
        df[k]=pd.to_numeric(df[k],errors="coerce")
    df=df.dropna(subset=["date","open","high","low","close"])
    df=df.sort_values("date").drop_duplicates("date",keep="last").reset_index(drop=True)
    df=df.loc[(df.date>=pd.Timestamp("2015-01-01"))&(df.date.dt.dayofweek<5)].reset_index(drop=True)
    assert len(df)>=1400, "Insufficient five-year data + warmup: "+str(len(df))
    if (df[["open","high","low","close"]]<=0).any().any():
        # ROC on nonpositive adjusted futures prices is not meaningful; reject rather than silently adjust.
        raise ValueError("Prezzi non positivi nella serie: ROC PMO non calcolabile")
    roc=100*(df.close/df.close.shift(1)-1)
    close_ema_basis=df.close
    ratio_used=False
    raw_path=Path("/tmp/HO_raw_only_during_run.csv")
    if ratio_pmo and raw_path.exists():
        raw=pd.read_csv(raw_path,parse_dates=["date"])
        raw.columns=[str(c).lower().strip() for c in raw.columns]
        raw=raw[["date","close"]].rename(columns={"close":"raw_close"})
        df=df.merge(raw,on="date",how="left",validate="one_to_one")
        if df.raw_close.notna().all():
            # On a roll day rebase PREVIOUS close to the CURRENT contract.
            # Unchanged contract days reduce to ordinary actual close/prev close.
            adjustment=df.raw_close-df.close
            aligned_prev=df.close.shift(1)+adjustment
            roll_roc=100*(df.raw_close/aligned_prev-1)
            valid=(aligned_prev.iloc[1:]>0).all() and (roll_roc.iloc[1:].abs()<60).all()
            if valid:
                roc=roll_roc
                multiplicative=(1+roc/100).fillna(1)
                cumlog=np.log(multiplicative).cumsum()
                close_ema_basis=np.exp(cumlog-cumlog.iloc[-1])*float(df.raw_close.iloc[-1])
                ratio_used=True
    pm=10*roc.ewm(alpha=2/35,adjust=False).mean().ewm(alpha=2/20,adjust=False).mean()
    sg=pm.ewm(span=10,adjust=False).mean()
    ema8=close_ema_basis.ewm(span=8,adjust=False).mean()
    dp=pm.diff();d=pm-sg; dd=d.diff()
    cup=(pm>sg)&(pm.shift(1)<=sg.shift(1))
    cdn=(pm<sg)&(pm.shift(1)>=sg.shift(1))
    up=(dp>0)&(dp.shift(1)<=0)
    dn=(dp<0)&(dp.shift(1)>=0)
    x=pm.abs()>=2.5
    df["sl"]=np.where(x,cup,up)&(close_ema_basis>ema8)
    df["ss"]=np.where(x,cdn,dn)&(close_ema_basis<ema8)
    df["dl"]=(dd>0)&(dd.shift(1)<=0)
    df["ds"]=(dd<0)&(dd.shift(1)>=0)
    df["el"]=cdn|(dn&(pm<=sg))
    df["es"]=cup|(up&(pm>=sg))
    df["pm"]=pm;df["sg"]=sg;df["ema8"]=ema8;df["diff"]=d;df["delta_diff"]=dd
    df["month"]=df.date.dt.to_period("M")
    mm=df.groupby("month").agg(h=("high","max"),l=("low","min"),c=("close","last"))
    p=(mm.h+mm.l+mm.c)/3
    mm["r3"]=mm.h+2*(p-mm.l);mm["s3"]=mm.l-2*(mm.h-p)
    pp=mm[["r3","s3"]].shift(1).reindex(df.month).reset_index(drop=True)
    df["r3"]=pp.r3;df["s3"]=pp.s3
    end=pd.Timestamp(END);start=pd.Timestamp(START)
    trials={}
    for label,prefix in [("S5_original_EMA8","s"),("DIFF_NO_EMA8_ALL_BANDS","d")]:
        pos=0;cash=0.0;entry=None;entry_dt=None;entry_signal=None
        trades=[];equity=[]
        for i in range(1,len(df)):
            r=df.iloc[i];prev=df.iloc[i-1]
            if r.date<start:continue
            if r.date>end:break
            reason=None
            if pos==1:
                if prev.el:reason="S5"
                elif pd.notna(prev.r3) and prev.close>=prev.r3:reason="P100_R3"
            elif pos==-1:
                if prev.es:reason="S5"
                elif pd.notna(prev.s3) and prev.close<=prev.s3:reason="P100_S3"
            if pos and reason:
                pnl=float(pos*(r.open-entry)*SIZE)
                cash+=pnl
                trades.append({"model":label,"side":"LONG" if pos==1 else "SHORT",
                   "entry_signal":entry_signal.date().isoformat(),
                   "entry_date":entry_dt.date().isoformat(),"entry_price":round(float(entry),5),
                   "exit_signal":prev.date.date().isoformat(),"exit_date":r.date.date().isoformat(),
                   "exit_price":round(float(r.open),5),"exit_reason":reason,"pnl_usd_6300gal":round(pnl,2)})
                pos=0;entry=None
            if pos==0:
                lng=bool(prev.sl if prefix=="s" else prev.dl)
                sht=bool(prev.ss if prefix=="s" else prev.ds)
                if lng!=sht:
                    pos=1 if lng else -1;entry=float(r.open);entry_dt=r.date;entry_signal=prev.date
            equity.append({"date":r.date.date().isoformat(),"equity_usd_6300gal":round(float(cash+pos*(r.close-entry)*SIZE if pos else cash),2)})
        cashcurve=np.array([x["equity_usd_6300gal"] for x in equity])
        peaks=np.maximum.accumulate(np.r_[0,cashcurve])[1:]
        closing=np.array([x["pnl_usd_6300gal"] for x in trades],dtype=float)
        openpos=None
        if pos:
            last=df.loc[df.date<=end].iloc[-1]
            openpos={"side":"LONG" if pos==1 else "SHORT",
              "entry_date":entry_dt.date().isoformat(),"entry_price":round(entry,5),
              "last_price":round(float(last.close),5),
              "unrealized_usd_6300gal":round(float(pos*(last.close-entry)*SIZE),2)}
        trials[label]={
            "pnl_usd_6300gal_inc_open":round(float(cashcurve[-1]),2),
            "pnl_usd_standard_42000gal_inc_open":round(float(cashcurve[-1])*42000/SIZE,2),
            "pnl_realized_usd_6300gal":round(cash,2),
            "max_drawdown_usd_6300gal":round(float(np.min(cashcurve-peaks)),2),
            "closed_trades":len(trades),
            "winrate_pct":round(float(np.mean(closing>0)*100),2) if len(closing) else None,
            "gross_profit_factor":round(float(closing[closing>0].sum()/abs(closing[closing<0].sum())),3) if (closing<0).any() else None,
            "open_position":openpos,
            "trades":trades,
            "equity_curve":equity
        }
    report={
      "instrument":"HO","product":"NY Harbor ULSD Heating Oil",
      "source":source,"preliminary":not source.get("roll_adjusted") or not ratio_used,
      "pmo_roc_basis":("contract-consistent percentage changes from raw+roll-adjusted"
          if ratio_used else "additive-roll-adjusted ROC; can distort PMO"),
      "ema8_basis":("ratio-linked price" if ratio_used else "additive adjusted close"),
      "p100_and_pnl_basis":"cash (difference) roll-adjusted OHLC",
      "start":START,"end":END,"first_record":df.date.iloc[0].date().isoformat(),
      "last_record":df.date.iloc[-1].date().isoformat(),"observations":len(df),
      "contract_gallons":42000,"model_quantity_gallons":SIZE,"quantity_label":"150 barili equivalenti = 6300 gal",
      "pmo":"DecisionPoint PMO 35,20,10; first alpha=2/35 second alpha=2/20; signal EMA10",
      "entry_energy_s5":"Se abs PMO >=2.5 incrocio direzionale nero rosso, altrimenti inversione pendenza nera; filtro close vs EMA8",
      "entry_energy_diff":"Delta(PMO nero - segnale rosso) inversione segno della pendenza; nessun filtro EMA8; ogni fascia",
      "exits":"La prima tra S5 opposto e P100 R3/S3 mensile Traditional; segnale close, esecuzione open seguente",
      "note":"Un trade alla volta; nessun costo/spread/finanziamento; non ricostruisce i singoli rollover CFD Plus500; PnL teorico USD.",
      "models":trials,
      "recent_bars":df.loc[df.date>=pd.Timestamp("2026-11-16"),
         ["date","open","high","low","close","pm","sg","diff","delta_diff","ema8","sl","ss","dl","ds","el","es"]].assign(date=lambda z:z.date.dt.strftime("%Y-%m-%d")).round(5).to_dict("records")
    }
    return report

def main():
    try:
        df,source,debug=get_data()
        baseline_additive=calculate(df,source,ratio_pmo=False)
        result=calculate(df,source,ratio_pmo=True)
        result["sensitivity_legacy_additive_pmo"]={
            "pmo_roc_basis":baseline_additive["pmo_roc_basis"],
            "models":{name:{k:v for k,v in model.items() if k not in ("trades","equity_curve")}
              for name,model in baseline_additive["models"].items()}}
        (OUT/"ho_backtest.json").write_text(json.dumps(result,indent=2,ensure_ascii=False,default=str)+"\n")
        (OUT/"ho_backtest_summary.json").write_text(json.dumps({k:v for k,v in result.items() if k not in ["models","recent_bars"]}|
          {"models":{k:{j:x for j,x in v.items() if j not in ["trades","equity_curve"]} for k,v in result["models"].items()},
           "recent_bars":result["recent_bars"],
           "pmo_roc_basis":result["pmo_roc_basis"],
           "ema8_basis":result["ema8_basis"],
           "sensitivity_legacy_additive_pmo":result["sensitivity_legacy_additive_pmo"]
          },indent=2,ensure_ascii=False,default=str)+"\n")
        alltrades=[]
        for v in result["models"].values():alltrades.extend(v["trades"])
        pd.DataFrame(alltrades).to_csv(OUT/"ho_backtest_trades.csv",index=False)
        debug["successful_source"]=source
        print("HO 5yr",source, {k:{i:v for i,v in x.items() if i not in ("trades","equity_curve")} for k,x in result["models"].items()})
    except Exception as e:
        debug=locals().get("debug",{"checks":[]})
        debug["error"]=repr(e)
        print("HO BACKTEST ERROR",repr(e),flush=True)
    (OUT/"ho_source_debug.json").write_text(json.dumps(debug,ensure_ascii=False,indent=2,default=str)+"\n")
if __name__=="__main__":main()
