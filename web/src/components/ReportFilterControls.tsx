import { useEffect, useState } from 'react'
import api from '../services/api'

export interface ReportSelection {
  start: string
  end: string
  vendorId: string
}

const browserTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
export const reportTimeZone = browserTimeZone === 'Asia/Calcutta' ? 'Asia/Kolkata' : browserTimeZone

export function dayInZone(value: Date, timezoneName: string) {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: timezoneName, year: 'numeric', month: '2-digit', day: '2-digit'
  }).formatToParts(value)
  const get = (type: string) => parts.find(part => part.type === type)?.value || ''
  return get('year') + '-' + get('month') + '-' + get('day')
}

export function defaultSelection(days = 30, timezoneName = reportTimeZone): ReportSelection {
  return {
    start: dayInZone(new Date(Date.now() - days * 86400000), timezoneName),
    end: dayInZone(new Date(), timezoneName),
    vendorId: '',
  }
}

export function validSelection(selection: ReportSelection) {
  return !!selection.start && !!selection.end && selection.start <= selection.end
}

export function reportParams(selection: ReportSelection, timezoneName = reportTimeZone) {
  return { start_date: selection.start, end_date: selection.end,
    vendor_id: selection.vendorId || undefined, timezone_name: timezoneName }
}

interface VendorOption { vendor_id: string; name: string }

export function VendorDateFilters({ value, onChange, timezoneName = reportTimeZone }:
  { value: ReportSelection; onChange: (value: ReportSelection) => void; timezoneName?: string }) {
  const [vendors, setVendors] = useState<VendorOption[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      try {
        const result: VendorOption[] = []
        let skip = 0
        while (!controller.signal.aborted) {
          const response = await api.get('/api/vendors', { params: { limit: 1000, skip }, signal: controller.signal })
          const page = response.data.vendors || []
          result.push(...page)
          skip += page.length
          if (!page.length || skip >= response.data.total) break
        }
        if (!controller.signal.aborted) setVendors(result.sort((a,b) => a.name.localeCompare(b.name)))
      } catch {
        if (!controller.signal.aborted) setError('Vendor list could not be loaded.')
      }
    }
    void load()
    return () => controller.abort()
  }, [])
  const inputClass = 'block w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500'
  return (
    <div className="flex flex-wrap items-end gap-4">
      <label className="block min-w-[200px] text-sm font-medium text-gray-700">
        Vendor
        <select aria-label="Vendor" className={inputClass} value={value.vendorId} onChange={e => onChange({...value, vendorId:e.target.value})}>
          <option value="">All vendors</option>
          {value.vendorId && !vendors.some(v => v.vendor_id === value.vendorId) && <option value={value.vendorId}>{value.vendorId}</option>}
          {vendors.map(v => <option key={v.vendor_id} value={v.vendor_id}>{v.name} ({v.vendor_id})</option>)}
        </select>
      </label>
      <label className="block text-sm font-medium text-gray-700">
        Start date
        <input type="date" className={inputClass} value={value.start} onChange={e => onChange({...value,start:e.target.value})}/>
      </label>
      <label className="block text-sm font-medium text-gray-700">
        End date
        <input type="date" className={inputClass} value={value.end} onChange={e => onChange({...value,end:e.target.value})}/>
      </label>
      <p className="text-xs text-gray-500 self-center">Dates: {timezoneName}</p>
      {!validSelection(value) && <p role="alert" className="text-sm text-red-700">Select a valid date range.</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  )
}

export function ReportDownloadButtons({ basePath, filename, params, disabled = false }:
  { basePath: string; filename: string; params: Record<string, string | undefined>; disabled?: boolean }) {
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  async function download(format: string) {
    setBusy(format); setError('')
    try {
      const response = await api.get(basePath + '/' + format, { params, responseType: 'blob' })
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = filename + '.' + format
      document.body.appendChild(link)
      link.click(); link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      setError('Download failed. Please retry.')
    } finally {
      setBusy('')
    }
  }
  return <div className="flex flex-wrap items-center gap-2">
    {['csv','pdf','geojson'].map(format => (
      <button type="button" key={format} onClick={() => void download(format)} disabled={disabled || !!busy}
        className="px-3 py-2 rounded-md border border-blue-500 text-blue-700 hover:bg-blue-50 disabled:opacity-50">
        {busy === format ? 'Downloading...' : 'Export ' + (format === 'geojson' ? 'GeoJSON' : format.toUpperCase())}
      </button>
    ))}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
  </div>
}
