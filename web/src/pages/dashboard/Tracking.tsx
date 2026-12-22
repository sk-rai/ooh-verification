import { useState, useEffect, useRef } from 'react'
import { MapContainer, TileLayer, Polyline, CircleMarker, Popup, useMap } from 'react-leaflet'
import type { LatLngExpression, LatLngBoundsExpression } from 'leaflet'
import Navigation from '../../components/Navigation'
import api from '../../services/api'
import { VendorDateFilters, ReportDownloadButtons, defaultSelection, reportParams, validSelection, reportTimeZone, dayInZone, type ReportSelection } from '../../components/ReportFilterControls'
import 'leaflet/dist/leaflet.css'

/**
 * Fits the map viewport to the selected route whenever it changes.
 * MapContainer only reads center/zoom at mount, so without this the map stays
 * at the initial (whole-country) view after a track is selected. This zooms to
 * frame just the vendor's plotted path.
 */
function FitToRoute({ positions }: { positions: LatLngExpression[] }) {
  const map = useMap()
  useEffect(() => {
    if (positions.length === 1) {
      map.setView(positions[0], 15)
    } else if (positions.length > 1) {
      map.fitBounds(positions as LatLngBoundsExpression, { padding: [40, 40], maxZoom: 16 })
    }
  }, [map, positions])
  return null
}

export default function Tracking() {
  const [summary, setSummary] = useState<any>(null)
  const [selectedTrack, setSelectedTrack] = useState<any>(null)
  const [loading, setLoading] = useState(true)
  const [dateRange, setDateRange] = useState<ReportSelection>(() => defaultSelection(7,'UTC'))
  const [error, setError] = useState('')
  const routeRequest = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    routeRequest.current?.abort()
    setSelectedTrack(null); setSummary(null); setError('')
    if (!validSelection(dateRange)) { setLoading(false); return () => controller.abort() }
    setLoading(true)
    api.get('/api/tracks/summary', { params:reportParams(dateRange,'UTC'), signal:controller.signal })
      .then(response => { if (!controller.signal.aborted) setSummary(response.data) })
      .catch(() => { if (!controller.signal.aborted) setError('Failed to load selected GPS tracks.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => {controller.abort(); routeRequest.current?.abort()}
  }, [dateRange])

  const viewTrack = async (vendorId: string, date: string) => {
    routeRequest.current?.abort()
    const controller = new AbortController()
    routeRequest.current = controller
    setSelectedTrack(null)
    try {
      const response = await api.get('/api/tracks/vendor/' + vendorId, {params:{date},signal:controller.signal})
      if (!controller.signal.aborted) setSelectedTrack(response.data)
    } catch {
      if (!controller.signal.aborted) setError('Failed to load the selected GPS route.')
    }
  }

  const trackPoints = selectedTrack?.points || []
  const polyline = trackPoints.filter((p: any) => p.lat && p.lon).map((p: any) => [p.lat, p.lon])
  const center: [number, number] = polyline.length > 0 ? polyline[0] : [20, 78]

  return (
    <div className="min-h-screen bg-gray-100">
      <Navigation />
      <main className="max-w-7xl mx-auto py-6 sm:px-6 lg:px-8">
        <div className="px-4 py-6 sm:px-0">
          <div className="mb-6">
            <h2 className="text-2xl font-bold text-gray-900">GPS Tracking</h2>
            <p className="text-gray-600 mt-1">Vendor GPS activity and route visualization</p>
          </div>

          <div className="bg-white shadow rounded-lg p-6 mb-6 space-y-4">
            <VendorDateFilters value={dateRange} onChange={setDateRange} timezoneName="UTC" />
            <ReportDownloadButtons basePath="/api/tracks/export"
              filename={'trustcapture-tracking-' + (dateRange.vendorId || 'all') + '-' + dateRange.start + '-' + dateRange.end}
              params={reportParams(dateRange,'UTC')} disabled={loading || !!error || !validSelection(dateRange)} />
            {error && <p role="alert" className="text-red-700">{error}</p>}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Map */}
            <div className="lg:col-span-2">
              <div className="bg-white shadow rounded-lg overflow-hidden">
                <MapContainer center={center} zoom={polyline.length > 0 ? 14 : 5} style={{ height: '500px', width: '100%' }} scrollWheelZoom={true}>
                  <TileLayer attribution='&copy; OpenStreetMap' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
                  {polyline.length > 0 && <FitToRoute positions={polyline} />}
                  {polyline.length > 0 && (
                    <>
                      <Polyline positions={polyline} pathOptions={{ color: '#3b82f6', weight: 3 }} />
                      {trackPoints.filter((p: any) => p.lat && p.lon).map((p: any, i: number) => (
                        <CircleMarker key={i} center={[p.lat, p.lon]} radius={5} pathOptions={{ color: i === 0 ? '#22c55e' : i === trackPoints.length - 1 ? '#ef4444' : '#3b82f6', fillOpacity: 0.8 }}>
                          <Popup>
                            <div className="text-xs">
                              <p>Time: {p.timestamp_ms ? new Date(p.timestamp_ms).toLocaleTimeString() : '-'}</p>
                              <p>Accuracy: {p.accuracy || '-'}m</p>
                              {p.battery_pct && <p>Battery: {p.battery_pct}%</p>}
                            </div>
                          </Popup>
                        </CircleMarker>
                      ))}
                    </>
                  )}
                </MapContainer>
                {selectedTrack && selectedTrack.stats && (
                  <div className="p-4 bg-blue-50 border-t">
                    <p className="text-sm"><strong>{selectedTrack.vendor_id}</strong> on {selectedTrack.date}</p>
                    <p className="text-sm text-gray-600">
                      {selectedTrack.stats.start_time?.substring(11,19) || '-'} → {selectedTrack.stats.end_time?.substring(11,19) || '-'} |
                      {selectedTrack.stats.duration_hours}h | {selectedTrack.stats.distance_km} km | {selectedTrack.point_count} points
                    </p>
                  </div>
                )}
              </div>
            </div>

            {/* Attendance Table */}
            <div className="lg:col-span-1">
              <div className="bg-white shadow rounded-lg p-4">
                <h3 className="text-lg font-medium text-gray-900 mb-4">GPS Track Log</h3>
                {loading ? <p className="text-gray-500 text-center py-4">Loading...</p> : (
                  <div className="space-y-2 max-h-[450px] overflow-y-auto">
                    {summary?.rows?.length === 0 && <p className="text-gray-500 text-center py-4">No tracking data yet</p>}
                    {(summary?.rows || []).map((row: any, i: number) => (
                      <button key={i} onClick={() => viewTrack(row.vendor_id, row.date)}
                        className={`w-full text-left p-3 rounded-lg border transition ${selectedTrack?.date === row.date && selectedTrack?.vendor_id === row.vendor_id ? 'border-blue-500 bg-blue-50' : 'border-gray-200 hover:border-gray-300'}`}>
                        <div className="flex justify-between items-start">
                          <div>
                            <p className="text-sm font-medium">{row.vendor_name || row.vendor_id}</p>
                            <p className="text-xs text-gray-500">{row.date}</p>
                          </div>
                          <div className="text-right">
                            <p className="text-sm font-medium">{row.duration_hours}h</p>
                            <p className="text-xs text-gray-500">{row.distance_km} km</p>
                          </div>
                        </div>
                        <div className="mt-1 text-xs text-gray-400">
                          {row.start_time || '-'} → {row.end_time || '-'} | {row.point_count} pings
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </main>
    </div>
  )
}
