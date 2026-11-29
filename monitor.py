#!/usr/bin/env python3
"""Indicative Daily PMO monitor. Never places orders."""
import datetime as dt
import html
import json
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
import requests

SYMBOLS={
 "BZ":("BZ=F","Brent","energy"),"CL":("CL=F","WTI","energy"),
 "HO":("HO=F","Heating Oil / ULSD","energy"),"NG":("NG=F","Gas naturale","energy"),
 "ZC":("ZC=F","Mais","agri"),
 "ZW":("ZW=F","Grano","agri"),"ZS":("ZS=F","Soia","agri")}
ZURICH=ZoneInfo("Europe/Zurich")

def download(ticker):
    errors=[]
    for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com"):
        for retry in range(2):
            try:
                url="https://"+host+"/v8/finance/chart/"+requests.utils.quote(ticker,safe="")
                r=requests.get(url,params={"range":"5y","interval":"1d","includePrePost":"false"},
                    headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"},timeout=25)
                r.raise_for_status()
                result=r.json()["chart"]["result"][0]
                meta=result["meta"]
                zone=ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
                quote=result["indicators"]["quote"][0]
                data=[]
                for i,t in enumerate(result["timestamp"]):
                    ohlc=[quote[c][i] for c in ("open","high","low","close")]
                    if any(x is None for x in ohlc):continue
                    data.append([dt.datetime.fromtimestamp(t,zone).date().isoformat(),*map(float,ohlc)])
                df=pd.DataFrame(data,columns=["date","open","high","low","close"])
                df=df.drop_duplicates("date",keep="last").sort_values("date").reset_index(drop=True)
                latest_raw_bar=str(df.date.iloc[-1]) if len(df) else None
                # CONVENZIONE OPERATIVA DEL 22/11/2026: Daily solo lunedi-venerdi.
                # Le eventuali barre domenicali indipendenti non fanno parte di
                # PMO/EMA8, di segnali o dei pivot mensili. NON fonderle con lunedi.
                weekend_mask=pd.to_datetime(df["date"]).dt.dayofweek>=5
                excluded_weekend_dates=df.loc[weekend_mask,"date"].tolist()
                df=df.loc[~weekend_mask].reset_index(drop=True)
                if len(df)<200:raise ValueError("Barre feriali insufficienti: "+str(len(df)))
                return df,{"provider":"Yahoo Finance","ticker":ticker,"exchange_tz":str(zone),
                  "bar_count":len(df),"latest_raw_provider_bar":latest_raw_bar,
                  "excluded_weekend_bar_count":len(excluded_weekend_dates),
                  "last_excluded_weekend_bar":excluded_weekend_dates[-1] if excluded_weekend_dates else None,
                  "session_policy":"SOLO LUN-VEN: barre sabato/domenica escluse da PMO, EMA8, segnali e Pivot",
                  "continuous_roll_adjusted":False,
                  "reference_url":"https://finance.yahoo.com/quote/"+ticker.replace("=","%3D")+"/history/"}
            except Exception as e:
                errors.append(type(e).__name__+": "+str(e))
                time.sleep(1+retry)
    raise RuntimeError("; ".join(errors[-4:]))

def indicators(df):
    df=df.copy()
    roc=100*(df.close/df.close.shift(1)-1)
    pm=10*roc.ewm(alpha=2/35,adjust=False).mean().ewm(alpha=2/20,adjust=False).mean()
    sg=pm.ewm(span=10,adjust=False).mean()
    ema=df.close.ewm(span=8,adjust=False).mean()
    dp=pm.diff()
    dd=(pm-sg).diff()
    df["pm"]=pm
    df["sg"]=sg
    df["ema"]=ema
    df["delta_d"]=dd
    df["extreme"]=pm.abs()>=2.5
    crossup=(pm>sg)&(pm.shift(1)<=sg.shift(1))
    crossdn=(pm<sg)&(pm.shift(1)>=sg.shift(1))
    slopeup=(dp>0)&(dp.shift(1)<=0)
    slopedn=(dp<0)&(dp.shift(1)>=0)
    df["s5_long"]=np.where(df.extreme,crossup,slopeup)&(df.close>ema)
    df["s5_short"]=np.where(df.extreme,crossdn,slopedn)&(df.close<ema)
    # Energy: l'inversione del differenziale e' il SOLO filtro di ingresso.
    # Calcoliamo EMA8 per informazione, ma NON la usiamo negli ingressi energy.
    df["diff_long"]=(dd>0)&(dd.shift(1)<=0)
    df["diff_short"]=(dd<0)&(dd.shift(1)>=0)
    df["diff_long_with_ema8"]=df["diff_long"]&(df.close>ema)
    df["diff_short_with_ema8"]=df["diff_short"]&(df.close<ema)
    df["exit_long"]=crossdn|(slopedn&(pm<=sg))
    df["exit_short"]=crossup|(slopeup&(pm>=sg))
    return df

def monthly_pivots(df,day):
    current=str(day)[:7]
    data=df.loc[df.date.str[:7]<current]
    if data.empty:return {}
    month=data.date.iloc[-1][:7]
    data=data.loc[data.date.str[:7]==month]
    hi=float(data.high.max());lo=float(data.low.min());cl=float(data.close.iloc[-1])
    p=(hi+lo+cl)/3
    return {"from_month":month,"pivot":round(p,5),
            "r3":round(hi+2*(p-lo),5),"s3":round(lo-2*(hi-p),5)}

def summarize(symbol,now):
    ticker,label,sector=SYMBOLS[symbol]
    raw,src=download(ticker)
    df=indicators(raw)
    latest=str(df.date.iloc[-1])
    today=now.astimezone(ZURICH).date().isoformat()
    # Today's Yahoo bar may be provisional. Never certify it automatically
    # just because the provider has published a row.
    provisional=latest>=today
    ix=-2 if provisional else -1
    r=df.iloc[ix]
    day=str(r.date)
    if day>today:raise ValueError("Timestamp futuro non valido")
    piv=monthly_pivots(raw,day) if sector=="energy" else {}
    entrytype="DIFF_NO_EMA8_ALL_BANDS" if sector=="energy" else "S5_EMA8"
    islong=bool(r.diff_long if sector=="energy" else r.s5_long)
    isshort=bool(r.diff_short if sector=="energy" else r.s5_short)
    # Session freshness check: never treat today's Yahoo candle as certified
    # unless a dedicated exchange-calendar/settlement validation is available.
    local_date=now.astimezone(ZURICH).date()
    last_expected=local_date
    while last_expected.weekday()>=5:
        last_expected-=dt.timedelta(days=1)
    expected=last_expected.isoformat()
    weekday=local_date.weekday()<5
    if weekday and latest<today:
        freshness_status="MISSING_CURRENT_SESSION"
        warning=("⚠️ CANDELA ODIERNA MANCANTE: ultima barra Yahoo "+
                 latest+"; seduta attesa "+today+". Segnali della seduta NON VERIFICABILI. "+
                 "Possibile festività o ritardo del provider.")
    elif weekday and provisional:
        freshness_status="UNCERTIFIED_CURRENT_SESSION"
        warning=("⚠️ CANDELA ODIERNA PRESENTE MA NON CONFERMATA: "+
                 latest+" disponibile nel feed, ma non certificata come definitiva. "+
                 "Calcoli basati sull'ultima candela precedente "+day+
                 "; nessun segnale di oggi può essere confermato.")
    elif not weekday and latest<expected:
        freshness_status="STALE_LAST_SESSION"
        warning=("⚠️ ULTIMA SEDUTA MANCANTE/IN RITARDO: attesa "+expected+
                 ", disponibile "+latest+". Possibile festività o ritardo dati.")
    else:
        freshness_status="NO_SESSION_EXPECTED" if not weekday else "CHECK_FEED"
        warning=None

    # FEED CONTINUO NON RETTIFICATO: un passaggio di scadenza puo'
    # generare falsi incroci PMO. Per NG e HO vicino a fine mese,
    # sospendiamo un segnale se il salto close-close supera il 5%.
    # E' solo una euristica e NON dimostra o esclude altri rollover.
    prev_close=float(df.iloc[ix-1].close)
    close_jump_pct=100*(float(r.close)/prev_close-1) if prev_close else None
    technical_candidate=("LONG" if islong else ("SHORT" if isshort else "NESSUNO"))
    near_ng_ho_expiry=(symbol in ("NG","HO") and int(day[8:10])>=23)
    rollover_suspect=bool(near_ng_ho_expiry and close_jump_pct is not None and
                          abs(close_jump_pct)>=5.0)
    if rollover_suspect:
        rollover_note=("⚠️ POSSIBILE DISCONTINUITÀ DA ROLLOVER "+symbol+": variazione fra "
                       "due chiusure consecutive della serie Yahoo front-month "+
                       format(close_jump_pct,"+.2f")+"%; finestra di scadenza. "+
                       "Segnale grezzo "+technical_candidate+" NON VERIFICABILE: "+
                       "confrontare le chiusure dello STESSO contratto e il PMO "
                       "di Plus500 prima di qualsiasi decisione.")
        warning=(warning+" | " if warning else "")+rollover_note
        freshness_status="ROLLOVER_RISK" 
        islong=False
        isshort=False
    return {
      "instrument":symbol,"name":label,"ticker":ticker,
      "source":src,"as_of":day,"latest_provider_bar":latest,
      "last_raw_provider_bar_including_sunday":src["latest_raw_provider_bar"],
      "excluded_weekend_bar_count":src["excluded_weekend_bar_count"],
      "daily_session_policy":"lunedi-venerdi; domenica ignorata, nessun segnale Daily domenicale",
      "expected_session_date":expected,
      "freshness_status":freshness_status,
      "warning":warning,
      "current_session_signal_confirmed":False,
      "today_bar_excluded_as_provisional":provisional,
      "feed_note":("Riga corrente non certificata: impiegata la candela precedente" if provisional
          else "Ultima candela precedente alla data odierna; finalità/provider da verificare"),
      "close":round(float(r.close),5),"pmo_black":round(float(r.pm),6),
      "pmo_red":round(float(r.sg),6),"pmo_difference":round(float(r.pm-r.sg),6),
      "delta_difference":round(float(r.delta_d),6),"ema8":round(float(r.ema),5),
      "extreme_band":bool(r.extreme),"entry_model":entrytype,
      "entry_long":islong,"entry_short":isshort,
      "energy_ema8_informational_only":sector=="energy",
      "energy_signal_with_ema8_for_comparison":({
          "long":bool(r.diff_long_with_ema8),"short":bool(r.diff_short_with_ema8)
      } if sector=="energy" else None),
      "technical_candidate_before_rollover_guard":technical_candidate,
      "rollover_risk":rollover_suspect,
      "close_to_close_jump_pct":round(close_jump_pct,3) if close_jump_pct is not None else None,
      "s5_exit_long":bool(r.exit_long),"s5_exit_short":bool(r.exit_short),
      "p100_standard_monthly":piv,
      "caution":"Feed front-month indicativo e non roll-adjusted; conferma obbligatoria su Plus500. Nessun ordine."
    }

def make_html(data):
    rows=[]
    for m in data["markets"]:
        if "error" in m:
            rows.append("<tr><td>"+html.escape(m["instrument"])+"</td><td colspan='10'>⚠️ FEED NON DISPONIBILE: "+html.escape(m["error"])+"</td></tr>")
        else:
            sig="LONG" if m["entry_long"] else ("SHORT" if m["entry_short"] else "Nessun nuovo ingresso")
            if m.get("warning"):
                sig="NON CONFERMATO ("+sig+" nella barra "+m["as_of"]+")"
            vals=[m["instrument"],m["as_of"],m["close"],m["pmo_black"],m["pmo_red"],
               m["delta_difference"],m["ema8"],sig,
               "Long: "+str(m["s5_exit_long"])+" / Short: "+str(m["s5_exit_short"]),
               json.dumps(m["p100_standard_monthly"],ensure_ascii=False),
               m.get("warning") or ("Nessuna seduta prevista oggi" if m["freshness_status"]=="NO_SESSION_EXPECTED" else m["freshness_status"])]
            rows.append("<tr>"+"".join("<td>"+html.escape(str(v))+"</td>" for v in vals)+"</tr>")
    body="".join(rows)
    alerts=data.get("warnings",[])
    alert_html=("<h2>⚠️ Avvisi sulla freschezza</h2><ul>"+
         "".join("<li>"+html.escape(item)+"</li>" for item in alerts)+"</ul>") if alerts else "<p>Nessun nuovo avviso di freschezza.</p>"
    return ("<!doctype html><html lang='it'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
      "<title>PMO Daily Energy e Agri</title><style>body{font:15px system-ui;margin:24px auto;max-width:1400px;padding:0 14px}"
      "table{border-collapse:collapse;display:block;overflow-x:auto}td,th{border:1px solid #aaa;padding:9px}th{background:#234;color:white}"
      "</style><h1>PMO Daily – futures indicativi</h1><p>Aggiornamento: "+html.escape(data["generated_at"])+
      "</p><p><strong>Non esegue ordini.</strong> Feed Yahoo front-month non equivalente a Plus500; confermare "
      "prezzi, indicatori, rollover, stato delle posizioni e Pivot nel broker. Le barre odierne sono escluse per prudenza. "
      "Per convenzione le eventuali barre SABATO/DOMENICA non alimentano PMO, EMA8 o Pivot; "
      "domenica sera non e prevista una nuova candela Daily da confermare.</p>"
      +alert_html+"<table><tr><th>Strumento</th><th>Barra usata</th><th>Close</th><th>PMO nero</th><th>Rosso</th>"
      "<th>Δ differenziale</th><th>EMA8</th><th>Ingresso teorico</th><th>Uscite S5 L/S</th><th>P100</th><th>AVVISO CANDELA</th></tr>"
      +body+"</table><h2>Dettaglio e limiti</h2><pre style='white-space:pre-wrap'>"+
      html.escape(json.dumps(data,ensure_ascii=False,indent=2))+"</pre></html>")

def main():
    now=dt.datetime.now(dt.timezone.utc)
    data={"generated_at":now.astimezone(ZURICH).isoformat(timespec="seconds"),
          "description":"Indicative historical front-month futures, no orders",
          "markets":[]}
    for symbol in SYMBOLS:
        try:
            x=summarize(symbol,now)
            data["markets"].append(x)
            print(symbol,x["as_of"],x["entry_model"],"LONG" if x["entry_long"] else "SHORT" if x["entry_short"] else "-")
        except Exception as e:
            data["markets"].append({"instrument":symbol,"error":str(e),
                                   "warning":"⚠️ FEED NON DISPONIBILE / DATI NON VERIFICABILI"})
            print(symbol,"ERROR",e,file=sys.stderr)
    data["warnings"]=[m["instrument"]+": "+m["warning"] for m in data["markets"] if m.get("warning")]
    data["warning_count"]=len(data["warnings"])
    data["report_note"]="I segnali sono teorici. Il dato DAILY di oggi non viene certificato automaticamente da Yahoo. Verifica Plus500."
    out=Path("docs");out.mkdir(exist_ok=True)
    (out/"pmo_daily.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (out/"index.html").write_text(make_html(data),encoding="utf-8")
    if all("error" in x for x in data["markets"]):
        raise SystemExit("Nessuna serie utilizzabile: controllare feed")

if __name__=="__main__":main()
