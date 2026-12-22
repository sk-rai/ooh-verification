
import { useEffect, useState } from 'react'
import api from '../services/api'
import { ReportDownloadButtons, reportParams, validSelection, type ReportSelection } from './ReportFilterControls'

interface AttendanceDay {
  date: string
  vendor_id: string
  vendor_name: string
  roster_status: string
  day_complete: boolean
  activity_status: string
  first_activity: string | null
  last_activity: string | null
  observed_span_hours: number | null
  gps_points: number
  gps_distance_km: number | null
  campaign_codes: string[]
  evidence_site_matches: number
  verified_evidence_sites: number
  gps_proximity_sites: number
  gps_only_sites: number
  site_names: string[]
  gps_only_site_names: string[]
  media_count: number
  photos: number
  videos: number
  voice_notes: number
  text_notes: number
  other_media: number
  verified: number
  flagged: number
  rejected: number
  pending_or_other: number
  quick_captures: number
  unmatched_campaign_media: number
  sealed_inspections: number
  received_timestamp_fallbacks: number
  latest_login_observed: boolean | null
  app_open_observed: boolean | null
  app_open_count: number
  duty_start_count: number
  duty_end_count: number
  first_duty_start: string | null
  last_duty_end: string | null
}

interface VendorMonth {
  month: string
  vendor_id: string
  vendor_name: string
  vendor_days: number
  activity_days: number
  no_recorded_activity_days: number
  media_count: number
  verified: number
  rejected: number
  evidence_site_matches: number
  verified_evidence_sites: number
  gps_points: number
  gps_distance_km: number
  sealed_inspections: number
}

interface SiteActivity {
  date: string
  vendor_id: string
  vendor_name: string
  site: string
  address: string
  campaign_codes: string[]
  kind: 'verified_evidence' | 'evidence_match' | 'gps_proximity'
  first_observed: string
  last_observed: string
  media_count: number
  verified_media: number
}

interface AttendanceData {
  period: { start: string; end: string; timezone: string; generated_at: string }
  summary: {
    roster_vendors: number
    vendors_with_activity: number
    roster_vendors_without_recorded_activity: number
    completed_no_record_days: number
    incomplete_no_record_days: number
    media_count: number
    evidence_site_matches: number
    verified_evidence_sites: number
    gps_points: number
    gps_only_sites: number
    sealed_inspections: number
    verified: number
    flagged: number
    rejected: number
    pending_or_other: number
  }
  rows: AttendanceDay[]
  vendor_summary: VendorMonth[]
  site_details: SiteActivity[]
  data_notes: string[]
}

const statusLabels: Record<string, string> = {
  field_activity: 'Field activity',
  quick_capture_only: 'Quick capture only',
  gps_activity_only: 'GPS activity only',
  latest_login_only: 'Latest login only',
  duty_recorded: 'Duty recorded',
  app_open_only: 'App opened only',
  no_recorded_activity: 'No recorded activity',
  not_due: 'Future date',
}
const siteLabels: Record<SiteActivity['kind'], string> = {
  verified_evidence: 'Verified evidence',
  evidence_match: 'Evidence location match',
  gps_proximity: 'GPS proximity only',
}
const statusClass: Record<string, string> = {
  field_activity: 'bg-green-100 text-green-800',
  quick_capture_only: 'bg-blue-100 text-blue-800',
  gps_activity_only: 'bg-blue-100 text-blue-800',
  latest_login_only: 'bg-indigo-100 text-indigo-800',
  no_recorded_activity: 'bg-amber-100 text-amber-900',
  not_due: 'bg-gray-100 text-gray-600',
}

function timeLabel(timestamp: string | null) {
  return timestamp ? timestamp.slice(11, 16) : '—'
}

function numberLabel(value: number | null, suffix = '') {
  return value === null ? '—' : String(value) + suffix
}

function Status({ status }: {status: string}) {
  return <span className={'inline-block px-2 py-1 text-xs rounded font-medium ' + (statusClass[status] || 'bg-gray-100 text-gray-800')}>
    {statusLabels[status] || status}
  </span>
}

const column = 'px-3 py-3 text-left text-xs font-semibold text-gray-600 align-bottom'
const cell = 'px-3 py-3 text-sm text-gray-800 align-top'
const muted = 'text-xs text-gray-500'

function DailyTable({ rows }: { rows: AttendanceDay[] }) {
  return <div className="overflow-x-auto">
    <table className="min-w-full divide-y divide-gray-200">
      <thead className="bg-gray-50"><tr>
        {['Date','Vendor','Activity','First / last activity','Sites','Media','GPS','App activity','Details'].map(label => <th key={label} scope="col" className={column}>{label}</th>)}
      </tr></thead>
      <tbody className="divide-y divide-gray-200">
        {rows.map(row => <tr key={row.date + '/' + row.vendor_id} className="hover:bg-gray-50">
          <td className={cell}><div>{row.date}</div>{!row.day_complete && <div className={muted}>Day incomplete</div>}</td>
          <td className={cell}><div className="font-medium">{row.vendor_name}</div><div className={muted}>{row.vendor_id}</div>
            {row.roster_status === 'historical_activity' && <div className={muted}>Historical activity</div>}</td>
          <td className={cell}><Status status={row.activity_status}/></td>
          <td className={cell}><div>{timeLabel(row.first_activity)} / {timeLabel(row.last_activity)}</div>
            <div className={muted}>Span {numberLabel(row.observed_span_hours, ' h')}</div></td>
          <td className={cell}><div>{row.evidence_site_matches} evidence</div><div className={muted}>{row.verified_evidence_sites} verified</div><div className={muted}>{row.gps_only_sites} GPS-only</div></td>
          <td className={cell}><div>{row.media_count} captures</div><div className={muted}>{row.sealed_inspections} inspections</div></td>
          <td className={cell}><div>{row.gps_points} points</div><div className={muted}>{numberLabel(row.gps_distance_km, ' km')}</div></td>
          <td className={cell}><div>Opened: {row.app_open_observed === null ? 'Unknown' : row.app_open_observed ? 'Yes' : 'No'}</div>
            <div className={muted}>Latest login: {row.latest_login_observed === true ? 'Recorded' : 'Unknown'}</div>
            <div className={muted}>Duty start: {timeLabel(row.first_duty_start)} ({row.duty_start_count})</div>
            <div className={muted}>Duty end: {timeLabel(row.last_duty_end)} ({row.duty_end_count})</div></td>
          <td className={cell}><details className="min-w-[150px]">
            <summary className="cursor-pointer text-blue-700">View activity</summary>
            <div className="space-y-1 mt-2 text-xs min-w-[240px]">
              <p>Campaigns: {row.campaign_codes.join(', ') || '—'}</p>
              <p>Evidence sites: {row.site_names.join('; ') || '—'}</p>
              <p>GPS-only sites: {row.gps_only_site_names.join('; ') || '—'}</p>
              <p>Photos {row.photos} · Videos {row.videos} · Voice {row.voice_notes} · Text {row.text_notes} · Other {row.other_media}</p>
              <p>Verified {row.verified} · Flagged {row.flagged} · Rejected {row.rejected} · Other {row.pending_or_other}</p>
              <p>Quick captures: {row.quick_captures}; unmatched campaign media: {row.unmatched_campaign_media}</p>
              {row.received_timestamp_fallbacks > 0 && <p>Upload-time fallback: {row.received_timestamp_fallbacks} records</p>}
            </div>
          </details></td>
        </tr>)}
      </tbody>
    </table>
    {!rows.length && <p className="p-6 text-center text-gray-500">No eligible vendors or historical activity in this selection.</p>}
  </div>
}

function MonthlyTable({rows}: {rows: VendorMonth[]}) {
  return <div className="overflow-x-auto"><table className="min-w-full divide-y divide-gray-200">
    <thead className="bg-gray-50"><tr>{['Month','Vendor','Roster days','Activity days','No recorded activity','Media','Verified / rejected','Evidence sites','Verified sites','GPS points','GPS distance','Inspections'].map(label=><th key={label} scope="col" className={column}>{label}</th>)}</tr></thead>
    <tbody className="divide-y divide-gray-200">{rows.map(row=><tr key={row.month+'/'+row.vendor_id}>
      <td className={cell}>{row.month}</td><td className={cell}>{row.vendor_name}<div className={muted}>{row.vendor_id}</div></td>
      <td className={cell}>{row.vendor_days}</td><td className={cell}>{row.activity_days}</td>
      <td className={cell}>{row.no_recorded_activity_days}</td><td className={cell}>{row.media_count}</td>
      <td className={cell}>{row.verified} / {row.rejected}</td><td className={cell}>{row.evidence_site_matches}</td>
      <td className={cell}>{row.verified_evidence_sites}</td><td className={cell}>{row.gps_points}</td>
      <td className={cell}>{row.gps_points ? numberLabel(row.gps_distance_km,' km') : '—'}</td>
      <td className={cell}>{row.sealed_inspections}</td>
    </tr>)}</tbody></table>{!rows.length && <p className="p-6 text-center text-gray-500">No monthly activity records.</p>}</div>
}

function SiteTable({rows}: {rows: SiteActivity[]}) {
  return <div className="overflow-x-auto"><table className="min-w-full divide-y divide-gray-200">
    <thead className="bg-gray-50"><tr>{['Date','Vendor','Site','Campaign','Evidence basis','First / last observation','Media','Verified'].map(label=><th key={label} scope="col" className={column}>{label}</th>)}</tr></thead>
    <tbody className="divide-y divide-gray-200">{rows.map((row,index)=><tr key={row.date+'/'+row.vendor_id+'/'+row.site+'/'+index}>
      <td className={cell}>{row.date}</td><td className={cell}>{row.vendor_name}<div className={muted}>{row.vendor_id}</div></td>
      <td className={cell}>{row.site}<div className={muted}>{row.address}</div></td>
      <td className={cell}>{row.campaign_codes.join(', ')}</td><td className={cell}>{siteLabels[row.kind]}</td>
      <td className={cell}>{timeLabel(row.first_observed)} / {timeLabel(row.last_observed)}</td>
      <td className={cell}>{row.media_count}</td><td className={cell}>{row.verified_media}</td>
    </tr>)}</tbody></table>{!rows.length && <p className="p-6 text-center text-gray-500">No matched sites in this selection.</p>}</div>
}

export default function AttendanceReport({ selection }: {selection: ReportSelection}) {
  const [report,setReport] = useState<AttendanceData | null>(null)
  const [loading,setLoading] = useState(true)
  const [error,setError] = useState('')
  const [section,setSection] = useState<'daily'|'monthly'|'sites'>('daily')
  const [retry,setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setReport(null); setError('')
    if (!validSelection(selection)) {setLoading(false); return () => controller.abort()}
    setLoading(true)
    api.get<AttendanceData>('/api/reports/attendance', {params:reportParams(selection),signal:controller.signal})
      .then(({data}) => { if (!controller.signal.aborted) setReport(data) })
      .catch(() => { if (!controller.signal.aborted) setError('Attendance report could not be loaded.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  },[selection,retry])

  if (loading) return <p role="status" className="bg-white rounded-lg p-6 text-gray-600">Loading attendance and field activity...</p>
  if (error) return <div role="alert" className="bg-red-50 rounded-lg p-5 text-red-800">
    {error} <button className="underline ml-2" onClick={()=>setRetry(n=>n+1)}>Retry</button>
  </div>
  if (!report) return <p className="text-gray-500">Select a valid reporting period.</p>

  const s=report.summary
  const metrics=[
    ['Roster vendors',s.roster_vendors],['Vendors with recorded activity',s.vendors_with_activity],
    ['Vendors with no recorded activity',s.roster_vendors_without_recorded_activity],
    ['Completed vendor-days without records',s.completed_no_record_days],
    ['Media records',s.media_count],['Evidence-linked site-days',s.evidence_site_matches],
    ['Verified site-days',s.verified_evidence_sites],['GPS samples',s.gps_points],
    ['GPS-only site indications',s.gps_only_sites],['Sealed inspections',s.sealed_inspections],
  ] as const
  const activeVendors=new Set(report.rows.filter(row=>!['no_recorded_activity','not_due'].includes(row.activity_status)).map(row=>row.vendor_id))
  const noActivity=new Map<string,string>()
  for (const row of report.rows) {
    if (row.roster_status==='enrolled' && row.activity_status==='no_recorded_activity' && !activeVendors.has(row.vendor_id)) noActivity.set(row.vendor_id,row.vendor_name)
  }
  return <section className="space-y-5">
    <div className="bg-white rounded-lg shadow p-5 space-y-3">
      <div className="flex flex-wrap justify-between items-center gap-3">
        <div><h3 className="text-xl font-semibold text-gray-900">Attendance & Field Activity</h3>
          <p className="text-sm text-gray-600">{report.period.start} to {report.period.end} · {report.period.timezone}</p></div>
        <ReportDownloadButtons basePath="/api/reports/attendance/export"
          filename={'attendance-' + (selection.vendorId || 'all') + '-' + selection.start + '-' + selection.end}
          params={{...reportParams(selection),detail:section}} />
      </div>
      <p className="text-sm text-gray-600">CSV exports the selected section. PDF includes the management summary, daily register and site details. GeoJSON includes matched locations.</p>
      <p className="text-sm text-amber-900 bg-amber-50 rounded p-3">Days with no recorded activity require confirmation against working schedules, leave and offline synchronization. App opening is known when a device sends an event. Duty times are vendor-declared.</p>
      {s.incomplete_no_record_days > 0 && <p className="text-sm text-gray-600">{s.incomplete_no_record_days} no-record vendor-days are still in progress.</p>}
    </div>
    <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-3">
      {metrics.map(([label,value])=><div key={label} className="bg-white rounded-lg shadow p-4">
        <p className="text-sm text-gray-600">{label}</p><p className="text-2xl font-semibold text-gray-900 mt-1">{value}</p>
      </div>)}
    </div>
    <div className="bg-white rounded-lg shadow p-4">
      <h4 className="font-semibold text-gray-900">Vendors without recorded activity in this period</h4>
      {noActivity.size ? <ul className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-2 mt-3 text-sm">{[...noActivity.entries()].map(([id,name])=><li key={id}>{name} <span className={muted}>({id})</span></li>)}</ul> :
        <p className="text-sm text-gray-500 mt-2">No vendors with recorded zero activity in this selection.</p>}
    </div>
    <div className="bg-white rounded-lg shadow overflow-hidden">
      <div className="flex flex-wrap border-b border-gray-200">
        {([['daily','Daily register'],['monthly','Monthly vendor summary'],['sites','Site activity']] as const).map(([key,label])=>
        <button key={key} type="button" aria-pressed={section===key} onClick={()=>setSection(key)}
          className={'px-4 py-3 text-sm font-medium border-b-2 '+(section===key?'border-blue-600 text-blue-700':'border-transparent text-gray-600 hover:text-blue-700')}>{label}</button>)}
      </div>
      {section==='daily' ? <DailyTable rows={report.rows}/> : section==='monthly' ? <MonthlyTable rows={report.vendor_summary}/> : <SiteTable rows={report.site_details}/>}
    </div>
    <details className="bg-white rounded-lg shadow p-4"><summary className="font-medium cursor-pointer">How this report is calculated</summary>
      <ul className="list-disc pl-5 text-sm text-gray-600 mt-3 space-y-1">{report.data_notes.map(note=><li key={note}>{note}</li>)}</ul>
      <p className="text-xs text-gray-500 mt-3">Generated {report.period.generated_at}</p>
    </details>
  </section>
}
