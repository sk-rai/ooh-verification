
"""Historical attendance evidence, scoped to the authenticated customer and roster."""
import csv
import io
import math
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.campaign import Campaign
from app.models.campaign_vendor_assignment import CampaignVendorAssignment
from app.models.vendor import Vendor
from app.models.vendor_client_association import VendorClientAssociation
from app.models.vendor_track import VendorTrack
from app.services.report_data import date_bounds, load_report_rows
from app.services.report_exports import ReportPDF, safe_csv_value


def zone_for(name):
    return ZoneInfo("Asia/Kolkata" if name == "Asia/Calcutta" else name)


def as_time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def valid_point(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat or lon):
        return (lat,lon)
    return None


def distance_m(a, b):
    # Reuse tracking's existing geodesic calculation.
    from app.api.tracks import haversine
    return haversine(a[0],a[1],b[0],b[1])


def site_key(site):
    return (round(site["lat"],5),round(site["lon"],5))


def unique_site(point, candidates):
    matches = {}
    if point:
        for site in candidates:
            if distance_m(point,(site["lat"],site["lon"])) <= site["radius"]:
                matches[site_key(site)] = site
    return next(iter(matches.values())) if len(matches)==1 else None


SITE_QUERY = """
SELECT c.campaign_id, c.campaign_code, c.name AS campaign_name,
       COALESCE(to_jsonb(l)->>'location_id',to_jsonb(l)->>'id') AS site_id,
       COALESCE(to_jsonb(l)->>'name',to_jsonb(l)->>'location_name',to_jsonb(l)->>'address',c.name) AS name,
       to_jsonb(l)->>'address' AS address,
       NULLIF(COALESCE(to_jsonb(l)->>'latitude',to_jsonb(l)->>'expected_latitude'),'')::double precision AS lat,
       NULLIF(COALESCE(to_jsonb(l)->>'longitude',to_jsonb(l)->>'expected_longitude'),'')::double precision AS lon,
       NULLIF(COALESCE(to_jsonb(l)->>'verification_radius_meters',to_jsonb(l)->>'tolerance_meters'),'')::double precision AS radius
FROM public.campaign_locations l
JOIN public.campaigns c ON c.campaign_id=l.campaign_id
WHERE c.client_id=:client AND c.tenant_id=:tenant
  AND (to_jsonb(l)->>'tenant_id' IS NULL OR to_jsonb(l)->>'tenant_id'=CAST(c.tenant_id AS text))
UNION ALL
SELECT c.campaign_id,c.campaign_code,c.name,l.profile_id::text,
       COALESCE(l.resolved_address,c.name),l.resolved_address,
       l.expected_latitude,l.expected_longitude,l.tolerance_meters
FROM public.location_profiles l JOIN public.campaigns c ON c.campaign_id=l.campaign_id
WHERE c.client_id=:client AND c.tenant_id=:tenant
"""


async def attendance_report(db, client, start_date, end_date, vendor_id=None, timezone_name="Asia/Kolkata"):
    try:
        first_day,last_day=date.fromisoformat(start_date),date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(400,"Attendance requires calendar dates (YYYY-MM-DD)") from None
    start,end=date_bounds(start_date,end_date,timezone_name)
    zone=zone_for(timezone_name)
    now=datetime.now(timezone.utc)
    scope={"client":client.client_id,"tenant":client.tenant_id}
    roster_query=(
        select(Vendor,VendorClientAssociation)
        .join(VendorClientAssociation,VendorClientAssociation.vendor_id==Vendor.vendor_id)
        .where(Vendor.tenant_id==client.tenant_id,
               VendorClientAssociation.tenant_id==client.tenant_id,
               VendorClientAssociation.client_id==client.client_id,
               VendorClientAssociation.enrolled_at<end,
               (VendorClientAssociation.deactivated_at.is_(None) |
                (VendorClientAssociation.deactivated_at>=start)))
    )
    if vendor_id:
        roster_query=roster_query.where(Vendor.vendor_id==vendor_id)
    roster={vendor.vendor_id:(vendor,association) for vendor,association in (await db.execute(roster_query)).all()}

    media=await load_report_rows(db,client,start_date,end_date,vendor_id=vendor_id,timezone_name=timezone_name)
    media_by_day=defaultdict(list)
    history_names={}
    for row in media:
        captured=as_time(row.get("captured_at"))
        if captured and start <= captured < min(end,now):
            key=(row["vendor_id"],captured.astimezone(zone).date())
            media_by_day[key].append((captured,row))
            if row.get("campaign_code"):
                history_names[row["vendor_id"]]=row["vendor_name"]

    sites=defaultdict(list)
    for item in (await db.execute(text(SITE_QUERY),scope)).mappings():
        site=dict(item)
        point=valid_point(site["lat"],site["lon"])
        if point and site["radius"] and site["radius"]>0:
            site.update(lat=point[0],lon=point[1],campaign_id=str(site["campaign_id"]))
            sites[site["campaign_code"]].append(site)

    # Sealed linked inspections are activity even when their forms need no photos.
    inspection_sql="""
        SELECT a.vendor_id, v.name AS vendor_name, s.id AS submission_id, s.submitted_at,
               c.campaign_code
        FROM public.inspection_campaign_link l
        JOIN public.inspection_assignment a ON a.id=l.inspection_assignment_id
        JOIN public.inspection_visit_submission s ON s.visit_id=l.visit_id AND s.sealed
        JOIN public.campaigns c ON c.campaign_id=l.campaign_id AND c.tenant_id=l.tenant_id
        JOIN public.vendors v ON v.vendor_id=a.vendor_id AND v.tenant_id=l.tenant_id
        WHERE l.tenant_id=:tenant AND l.owner_client_id=:client AND c.client_id=:client
          AND s.submitted_at >= :start AND s.submitted_at < :end
    """
    params=scope|{"start":start,"end":min(end,now)}
    if vendor_id:
        inspection_sql+=" AND a.vendor_id=:vendor"
        params["vendor"]=vendor_id
    inspection_by_day=defaultdict(dict)
    for item in (await db.execute(text(inspection_sql),params)).mappings():
        record=dict(item)
        submitted=as_time(record["submitted_at"])
        key=(record["vendor_id"],submitted.astimezone(zone).date())
        inspection_by_day[key][str(record["submission_id"])]=record
        history_names[record["vendor_id"]]=record["vendor_name"]

    # Existing entitlement is applied to the stored track row. For historically
    # delayed batches, also check entitlement on the UTC collection date.
    gps_by_day=defaultdict(dict)
    assignments=defaultdict(list)
    if roster:
        assignment_query=(
            select(CampaignVendorAssignment.vendor_id,Campaign.client_id,
                   Campaign.campaign_code,Campaign.start_date,Campaign.end_date,
                   CampaignVendorAssignment.assigned_at)
            .join(Campaign,Campaign.campaign_id==CampaignVendorAssignment.campaign_id)
            .where(Campaign.tenant_id==client.tenant_id,
                   CampaignVendorAssignment.vendor_id.in_(list(roster)),
                   Campaign.end_date>=start-timedelta(days=1),
                   Campaign.start_date<end+timedelta(days=1))
        )
        for row in (await db.execute(assignment_query)).all():
            assignments[row.vendor_id].append(row)

        from app.api.tracks import _visible_to
        query=select(VendorTrack).where(
            VendorTrack.tenant_id==client.tenant_id,
            VendorTrack.vendor_id.in_(list(roster)),
            VendorTrack.track_date>=start.date(),
            _visible_to(client.client_id),
        )
        for track in (await db.execute(query)).scalars():
            owner=roster[track.vendor_id][0]
            for sample in track.points or []:
                if not isinstance(sample,dict):
                    continue
                try:
                    ms=int(sample.get("timestamp_ms"))
                    event=datetime.fromtimestamp(ms/1000,timezone.utc)
                except (TypeError,ValueError,OverflowError,OSError):
                    continue
                if not start<=event<min(end,now):
                    continue
                covering=[row for row in assignments[track.vendor_id]
                          if as_time(row.start_date).astimezone(timezone.utc).date()<=event.date()<=as_time(row.end_date).astimezone(timezone.utc).date()]
                if not (any(row.client_id==client.client_id for row in covering) or
                        (not covering and owner.created_by_client_id==client.client_id)):
                    continue
                point=valid_point(sample.get("lat"),sample.get("lon"))
                if point:
                    gps_by_day[track.vendor_id,event.astimezone(zone).date()][ms]=(event,point)

    events_by_day=defaultdict(list)
    if roster:
        event_query=text("""
            SELECT e.vendor_id,e.event_type,e.occurred_at
            FROM public.vendor_activity_events e
            JOIN public.vendor_client_associations a ON a.vendor_id=e.vendor_id AND a.tenant_id=e.tenant_id
            WHERE e.tenant_id=:tenant AND a.client_id=:client
              AND e.vendor_id=ANY(CAST(:vendors AS varchar[]))
              AND (e.client_id=:client OR (e.client_id IS NULL AND e.event_type='app_open'))
              AND a.enrolled_at<=e.occurred_at AND (a.deactivated_at IS NULL OR a.deactivated_at>e.occurred_at)
              AND e.occurred_at>=:start AND e.occurred_at<:end
            ORDER BY e.occurred_at,e.event_type
        """)
        for event in (await db.execute(event_query,params|{"vendors":list(roster)})).mappings():
            events_by_day[event["vendor_id"],event["occurred_at"].astimezone(zone).date()].append(event)

    observed_by_date=defaultdict(set)
    for vid,day in set(media_by_day)|set(inspection_by_day):
        observed_by_date[day].add(vid)
    rows, site_details = [], []
    day=first_day
    while day<=last_day:
        day_start=datetime.combine(day,time.min,zone).astimezone(timezone.utc)
        day_end=datetime.combine(day+timedelta(days=1),time.min,zone).astimezone(timezone.utc)
        eligible={}
        for vid,(vendor,association) in roster.items():
            enrolled=as_time(association.enrolled_at)
            deactivated=as_time(association.deactivated_at)
            if (not enrolled or enrolled<day_end) and (not deactivated or day_start<deactivated):
                eligible[vid]=vendor.name
        # Customer-owned historical work remains visible when an association was removed.
        enrolled_ids=set(eligible)
        for vid in observed_by_date[day]:
            if vid not in eligible and vid in history_names:
                eligible[vid]=history_names[vid]
        for vid,name in sorted(eligible.items(),key=lambda x:(x[1].casefold(),x[0])):
            enrolled_vendor=vid in enrolled_ids
            vendor=roster[vid][0] if enrolled_vendor else None
            key=(vid,day)
            captures=sorted(media_by_day[key],key=lambda x:x[0])
            inspections=list(inspection_by_day[key].values())
            points=sorted(gps_by_day[key].values(),key=lambda x:x[0]) if enrolled_vendor else []
            login=as_time(vendor.last_login_at) if vendor else None
            login_today=bool(login and day_start<=login<min(day_end,now))
            kinds=Counter(row["evidence_type"] for _,row in captures)
            statuses=Counter(row["status"] for _,row in captures)
            evidence_sites=defaultdict(list)
            activity_campaigns=set()
            unmatched=0
            for captured,row in captures:
                code=row.get("campaign_code")
                if not code:
                    continue
                activity_campaigns.add(code)
                point=valid_point(row["latitude"],row["longitude"]) if row.get("has_location") else None
                match=unique_site(point,sites[code])
                if match:
                    evidence_sites[site_key(match)].append((captured,row,match))
                else:
                    unmatched+=1
            for item in inspections:
                activity_campaigns.add(item["campaign_code"])
            gps_sites={}
            for event,point in points:
                candidates=[site for assignment in assignments[vid]
                            if assignment.client_id==client.client_id
                            and max(as_time(assignment.start_date),as_time(assignment.assigned_at) or as_time(assignment.start_date))<=event<as_time(assignment.end_date)
                            for site in sites[assignment.campaign_code]]
                match=unique_site(point,candidates)
                if match:
                    code=site_key(match)
                    if code not in gps_sites:
                        gps_sites[code]=(event,event,match)
                    else:
                        gps_sites[code]=(gps_sites[code][0],event,match)
            verified_sites=set()
            for loc,entries in evidence_sites.items():
                verified=sum(record["status"]=="verified" for _,record,_ in entries)
                if verified: verified_sites.add(loc)
                site=entries[0][2]
                site_details.append({
                    "date":day.isoformat(),"vendor_id":vid,"vendor_name":name,
                    "site":site["name"],"address":site.get("address") or "",
                    "campaign_codes":sorted({record["campaign_code"] for _,record,_ in entries}),
                    "lat":site["lat"],"lon":site["lon"],"kind":"verified_evidence" if verified else "evidence_match",
                    "first_observed":entries[0][0].astimezone(zone).isoformat(),
                    "last_observed":entries[-1][0].astimezone(zone).isoformat(),
                    "media_count":len(entries),"verified_media":verified,
                })
            for loc,(first,last,site) in gps_sites.items():
                if loc not in evidence_sites:
                    site_details.append({
                        "date":day.isoformat(),"vendor_id":vid,"vendor_name":name,
                        "site":site["name"],"address":site.get("address") or "",
                        "campaign_codes":[site["campaign_code"]],"lat":site["lat"],"lon":site["lon"],
                        "kind":"gps_proximity","first_observed":first.astimezone(zone).isoformat(),
                        "last_observed":last.astimezone(zone).isoformat(),"media_count":0,"verified_media":0,
                    })
            times=[ts for ts,_ in captures]+[ts for ts,_ in points]+[as_time(i["submitted_at"]) for i in inspections]
            events=events_by_day[key]
            opens=[event["occurred_at"] for event in events if event["event_type"]=="app_open"]
            starts=[event["occurred_at"] for event in events if event["event_type"]=="duty_start"]
            ends=[event["occurred_at"] for event in events if event["event_type"]=="duty_end"]
            times.extend(event["occurred_at"] for event in events)
            if login_today: times.append(login)
            observed_first=min(times) if times else None
            observed_last=max(times) if times else None
            if inspections or activity_campaigns: status="field_activity"
            elif captures: status="quick_capture_only"
            elif points: status="gps_activity_only"
            elif starts or ends: status="duty_recorded"
            elif opens: status="app_open_only"
            elif login_today: status="latest_login_only"
            elif day_start>=now: status="not_due"
            else: status="no_recorded_activity"
            distance=0.0
            for (t1,p1),(t2,p2) in zip(points,points[1:]):
                seconds=(t2-t1).total_seconds()
                leg=distance_m(p1,p2)
                if 0<seconds<=300 and leg/seconds<=55:
                    distance+=leg
            rows.append({
                "date":day.isoformat(),"vendor_id":vid,"vendor_name":name,
                "roster_status":"enrolled" if enrolled_vendor else "historical_activity",
                "association_status_at_report":roster[vid][1].status.value if enrolled_vendor else None,
                "vendor_status_at_report":vendor.status.value if vendor else None,
                "day_complete":day_end<=now,"activity_status":status,
                "first_activity":observed_first.astimezone(zone).isoformat() if observed_first else None,
                "last_activity":observed_last.astimezone(zone).isoformat() if observed_last else None,
                "observed_span_hours":round((observed_last-observed_first).total_seconds()/3600,2) if times else None,
                "gps_points":len(points),"gps_distance_km":round(distance/1000,2) if points else None,
                "campaign_count":len(activity_campaigns),"campaign_codes":sorted(activity_campaigns),
                "evidence_site_matches":len(evidence_sites),"verified_evidence_sites":len(verified_sites),
                "gps_proximity_sites":len(gps_sites),"gps_only_sites":len(set(gps_sites)-set(evidence_sites)),
                "site_names":sorted({entries[0][2]["name"] for entries in evidence_sites.values()}),
                "gps_only_site_names":sorted({site["name"] for key,(_,_,site) in gps_sites.items() if key not in evidence_sites}),
                "media_count":len(captures),"photos":kinds["photo"],"videos":kinds["video"],
                "voice_notes":kinds["voice_note"],"text_notes":kinds["text_note"],
                "other_media":len(captures)-sum(kinds[k] for k in ("photo","video","voice_note","text_note")),
                "verified":statuses["verified"],"flagged":statuses["flagged"],"rejected":statuses["rejected"],
                "pending_or_other":len(captures)-sum(statuses[k] for k in ("verified","flagged","rejected")),
                "quick_captures":sum(not row.get("campaign_code") for _,row in captures),
                "unmatched_campaign_media":unmatched,"sealed_inspections":len(inspections),
                "received_timestamp_fallbacks":sum(row.get("timestamp_source")=="received" for _,row in captures),
                "latest_login_observed":True if login_today else None,
                "app_open_observed":True if opens else None,
                "app_open_count":len(opens),
                "duty_start_count":len(starts),"duty_end_count":len(ends),
                "first_duty_start":min(starts).astimezone(zone).isoformat() if starts else None,
                "last_duty_end":max(ends).astimezone(zone).isoformat() if ends else None,
            })
        day+=timedelta(days=1)

    statuses=Counter(row["activity_status"] for row in rows)
    active={row["vendor_id"] for row in rows if row["activity_status"] not in ("no_recorded_activity","not_due")}
    roster_active=active.intersection(roster)
    totals={key:sum(row[key] for row in rows) for key in ("media_count","photos","videos","voice_notes","text_notes","other_media",
           "verified","flagged","rejected","pending_or_other","gps_points","evidence_site_matches","verified_evidence_sites",
           "gps_proximity_sites","gps_only_sites","sealed_inspections","unmatched_campaign_media",
           "app_open_count","duty_start_count","duty_end_count")}
    summary={"roster_vendors":len(roster),"vendors_with_activity":len(roster_active),
             "roster_vendors_without_recorded_activity":len(roster)-len(roster_active),
             "historical_vendors_with_activity":len(active-set(roster)),
             "vendor_days":len(rows),"activity_days":len(rows)-statuses["no_recorded_activity"]-statuses["not_due"],
             "no_recorded_activity_days":statuses["no_recorded_activity"],
             "completed_no_record_days":sum(row["activity_status"]=="no_recorded_activity" and row["day_complete"] for row in rows),
             "incomplete_no_record_days":sum(row["activity_status"]=="no_recorded_activity" and not row["day_complete"] for row in rows),
             "not_due_days":statuses["not_due"],"status_counts":dict(statuses),**totals}
    monthly=defaultdict(list)
    for row in rows: monthly[(row["date"][:7],row["vendor_id"],row["vendor_name"])].append(row)
    vendor_summary=[]
    for (month,vid,name),items in sorted(monthly.items()):
        vendor_summary.append({"month":month,"vendor_id":vid,"vendor_name":name,"vendor_days":len(items),
            "activity_days":sum(r["activity_status"] not in ("no_recorded_activity","not_due") for r in items),
            "no_recorded_activity_days":sum(r["activity_status"]=="no_recorded_activity" for r in items),
            **{key:sum(r[key] for r in items) for key in totals},
            "gps_distance_km":round(sum(r["gps_distance_km"] or 0 for r in items),2)})
    return {"period":{"start":start_date,"end":end_date,"timezone":zone.key,"generated_at":now.astimezone(zone).isoformat()},
            "summary":summary,"rows":rows,"site_details":site_details,"vendor_summary":vendor_summary,
            "data_notes":[
                "No recorded activity requires confirmation against schedules, leave and offline work.",
                "App opening is known only when a device sends an event. Latest login is an authentication snapshot. Duty start/end are vendor-declared customer-specific events; they do not independently establish paid work hours.",
                "Site matches use current configured locations; GPS proximity is an indication, not a confirmed visit.",
                "GPS distance is estimated from adjacent samples within five minutes; observed span is not duty hours.",
                "Vendor associations and campaign memberships reflect records retained in the database.",
            ]}


def attendance_csv(report, detail="daily"):
    key="rows" if detail=="daily" else ("site_details" if detail=="sites" else "vendor_summary")
    rows=report[key]
    daily_fields=["date","vendor_id","vendor_name","roster_status","association_status_at_report","vendor_status_at_report","day_complete","activity_status","first_activity","last_activity",
        "observed_span_hours","gps_points","gps_distance_km","campaign_count","campaign_codes","evidence_site_matches","verified_evidence_sites",
        "gps_proximity_sites","gps_only_sites","site_names","gps_only_site_names","media_count","photos","videos","voice_notes","text_notes",
        "other_media","verified","flagged","rejected","pending_or_other","quick_captures","unmatched_campaign_media","sealed_inspections",
        "received_timestamp_fallbacks","latest_login_observed","app_open_observed","app_open_count","duty_start_count","duty_end_count","first_duty_start","last_duty_end"]
    site_fields=["date","vendor_id","vendor_name","site","address","campaign_codes","lat","lon","kind","first_observed","last_observed","media_count","verified_media"]
    monthly_fields=["month","vendor_id","vendor_name","vendor_days","activity_days","no_recorded_activity_days",
        "media_count","photos","videos","voice_notes","text_notes","other_media","verified","flagged","rejected",
        "pending_or_other","gps_points","evidence_site_matches","verified_evidence_sites","gps_proximity_sites",
        "gps_only_sites","sealed_inspections","unmatched_campaign_media","gps_distance_km","app_open_count","duty_start_count","duty_end_count"]
    fields=daily_fields if detail=="daily" else site_fields if detail=="sites" else monthly_fields
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([safe_csv_value("; ".join(str(x) for x in row.get(k,[])) if isinstance(row.get(k),list) else
            "Unknown" if k in ("latest_login_observed","app_open_observed") and row.get(k) is None else row.get(k)) for k in fields])
    return out.getvalue()


def attendance_geojson(report):
    return {"type":"FeatureCollection","features":[
        {"type":"Feature","geometry":{"type":"Point","coordinates":[row["lon"],row["lat"]]},
         "properties":{k:v for k,v in row.items() if k not in ("lat","lon")}}
        for row in report["site_details"]]}


def attendance_pdf(report, customer_name):
    pdf=ReportPDF(orientation="L",format="A4")
    fonts=Path("/usr/share/fonts/truetype/dejavu")
    pdf.add_font("DejaVu",fname=str(fonts/"DejaVuSans.ttf"))
    pdf.add_font("DejaVu",style="B",fname=str(fonts/"DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(auto=True,margin=18)
    period=report["period"]
    summary=report["summary"]
    def heading(title):
        pdf.add_page(); pdf.set_font("DejaVu","B",16)
        pdf.cell(0,10,title,new_x="LMARGIN",new_y="NEXT")
        pdf.set_font("DejaVu",size=10)
        pdf.multi_cell(0,6,f"{customer_name} | {period['start']} to {period['end']} | {period['timezone']}",
                       new_x="LMARGIN",new_y="NEXT")
        pdf.ln(2)
    def paragraph(value):
        pdf.set_font("DejaVu",size=10); pdf.multi_cell(0,6,value,new_x="LMARGIN",new_y="NEXT")
    def section(title,records,columns,widths):
        heading(title)
        if not records: paragraph("No records in the selected period."); return
        pdf.set_font("DejaVu",size=8)
        with pdf.table(col_widths=widths,line_height=4.5) as table:
            header=table.row()
            for label,_ in columns: header.cell(label)
            for record in records:
                row=table.row()
                for _,key in columns:
                    value=record.get(key)
                    if isinstance(value,list): value="; ".join(str(x) for x in value)
                    row.cell("" if value is None else str(value))
    heading("TrustCapture - Attendance and field activity")
    paragraph(f"Generated: {period['generated_at']}")
    paragraph(f"Roster vendors: {summary['roster_vendors']} | With activity: {summary['vendors_with_activity']} | No recorded activity: {summary['roster_vendors_without_recorded_activity']}")
    paragraph(f"Vendor-days with activity: {summary['activity_days']} | Completed days with no record: {summary['completed_no_record_days']} | In-progress days with no record: {summary['incomplete_no_record_days']}")
    paragraph(f"Media: {summary['media_count']} | Verified: {summary['verified']} | Flagged: {summary['flagged']} | Rejected: {summary['rejected']} | Sealed inspections: {summary['sealed_inspections']} | GPS samples: {summary['gps_points']}")
    paragraph(f"Evidence site matches: {summary['evidence_site_matches']} | Verified site matches: {summary['verified_evidence_sites']} | GPS-only proximity: {summary['gps_only_sites']}")
    for note in report["data_notes"]: paragraph(note)
    section("Monthly vendor summary",report["vendor_summary"],[
        ("Month","month"),("Vendor ID","vendor_id"),("Vendor","vendor_name"),("Days","vendor_days"),
        ("Activity days","activity_days"),("No record days","no_recorded_activity_days"),
        ("Media","media_count"),("Verified sites","verified_evidence_sites"),("GPS points","gps_points"),("Inspections","sealed_inspections")
    ],(23,20,50,18,25,28,20,25,25,25))
    section("Daily vendor activity register",report["rows"],[
        ("Date","date"),("Vendor ID","vendor_id"),("Vendor","vendor_name"),("Activity","activity_status"),
        ("First activity","first_activity"),("Last activity","last_activity"),("GPS pts","gps_points"),
        ("GPS km","gps_distance_km"),("Evidence sites","evidence_site_matches"),("Verified sites","verified_evidence_sites"),
        ("Media","media_count"),("Inspections","sealed_inspections")
    ],(23,18,37,42,36,36,15,15,18,18,14,18))
    section("App opening and duty records",report["rows"],[
        ("Date","date"),("Vendor ID","vendor_id"),("Vendor","vendor_name"),("App opens","app_open_count"),
        ("First duty start","first_duty_start"),("Last duty end","last_duty_end"),
        ("Starts","duty_start_count"),("Ends","duty_end_count")
    ],(23,20,48,20,50,50,20,20))
    section("Site evidence and GPS proximity",report["site_details"],[
        ("Date","date"),("Vendor","vendor_name"),("Site","site"),("Campaign","campaign_codes"),
        ("Evidence type","kind"),("First observation","first_observed"),("Media","media_count"),("Verified","verified_media")
    ],(23,40,63,35,31,40,20,25))
    return bytes(pdf.output())
