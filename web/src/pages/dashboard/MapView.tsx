import { useState, useEffect } from 'react'
import { MapContainer, TileLayer, CircleMarker, Popup, useMap, Polyline } from 'react-leaflet'
import Navigation from '../../components/Navigation'
import api from '../../services/api'
import { VendorDateFilters, ReportDownloadButtons, defaultSelection, reportParams, validSelection, reportTimeZone, dayInZone, type ReportSelection } from '../../components/ReportFilterControls'
import 'leaflet/dist/leaflet.css'

interface PhotoLocation {
  photo_id: string
  campaign_name: string
  campaign_code: string
  vendor_name: string
  vendor_id: string
  latitude: number
  longitude: number
  verification_status: string
  confidence: number
  flags: string[]
  captured_at: string
  thumbnail_url?: string
  photo_url?: string
}

// Component to fly map to selected photo location
function FlyToLocation({ photo }: { photo: PhotoLocation | null }) {
  const map = useMap()
  useEffect(() => {
    if (photo && photo.latitude && photo.longitude) {
      map.flyTo([photo.latitude, photo.longitude], 16, { duration: 1 })
    }
  }, [photo, map])
  return null
}

export default function MapView() {
  const [photos, setPhotos] = useState<PhotoLocation[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedPhoto, setSelectedPhoto] = useState<PhotoLocation | null>(null)
  const [filters, setFilters] = useState({ campaign: '', status: '' })
  const [campaigns, setCampaigns] = useState<Array<{ campaign_id: string; campaign_code: string; name: string }>>([])
  const [selection, setSelection] = useState<ReportSelection>(() => defaultSelection())

  useEffect(() => {
    const controller = new AbortController()
    setSelectedPhoto(null); setPhotos([]); setError('')
    if (!validSelection(selection)) { setLoading(false); return () => controller.abort() }
    setLoading(true)
    Promise.all([
      api.get('/api/photos/locations', { params: {...reportParams(selection),campaign_code:filters.campaign || undefined,status_filter:filters.status || undefined}, signal:controller.signal }),
      api.get('/api/campaigns', { params:{limit:1000}, signal:controller.signal }),
    ]).then(([photosRes,campaignsRes]) => {
      if (controller.signal.aborted) return
      setPhotos((photosRes.data.features || []).map((f: any) => ({
        photo_id:f.properties.photo_id, latitude:f.geometry.coordinates[1], longitude:f.geometry.coordinates[0],
        verification_status:f.properties.status, confidence:f.properties.confidence, flags:f.properties.flags,
        campaign_name:f.properties.campaign_name, campaign_code:f.properties.campaign_code,
        vendor_id:f.properties.vendor_id, vendor_name:f.properties.vendor_name,
        photo_url:f.properties.photo_url, thumbnail_url:f.properties.thumbnail_url, captured_at:f.properties.captured_at,
      })))
      setCampaigns(campaignsRes.data.campaigns || [])
    }).catch(() => { if (!controller.signal.aborted) setError('Failed to load selected map locations.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [selection,filters])

  const getStatusColor = (status: string): string => {
    switch (status) {
      case 'verified': return '#22c55e'
      case 'rejected': case 'failed': return '#ef4444'
      case 'pending': return '#eab308'
      default: return '#6b7280'
    }
  }

  const getStatusDotClass = (status: string) => {
    switch (status) {
      case 'verified': return 'bg-green-500'
      case 'rejected': case 'failed': return 'bg-red-500'
      case 'pending': return 'bg-yellow-500'
      default: return 'bg-gray-500'
    }
  }

  const formatDate = (dateStr: string) => {
    if (!dateStr) return 'N/A'
    try {
      const d = new Date(dateStr)
      if (isNaN(d.getTime())) return 'N/A'
      return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    } catch { return 'N/A' }
  }

  const filteredPhotos = photos

  const center: [number, number] = filteredPhotos.length > 0
    ? [
        filteredPhotos.reduce((s, p) => s + p.latitude, 0) / filteredPhotos.length,
        filteredPhotos.reduce((s, p) => s + p.longitude, 0) / filteredPhotos.length,
      ]
    : [20, 0]

  return (
    <div className="min-h-screen bg-gray-100">
      <Navigation />
      <main className="max-w-7xl mx-auto py-6 sm:px-6 lg:px-8">
        <div className="px-4 py-6 sm:px-0">
          <div className="mb-6">
            <h2 className="text-2xl font-bold text-gray-900">Map View</h2>
            <p className="text-gray-600 mt-1">Visualize photo locations on a map</p>
          </div>

          {error && (
            <div className="mb-4 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded">{error}</div>
          )}

          {/* Filters */}
          <div className="bg-white shadow rounded-lg p-6 mb-6 space-y-4">
            <VendorDateFilters value={selection} onChange={setSelection} />
            <div className="flex flex-wrap items-end gap-4">
              <div className="flex-1 min-w-[200px]">
                <label className="block text-sm font-medium text-gray-700 mb-1">Campaign</label>
                <select value={filters.campaign} onChange={(e) => setFilters({ ...filters, campaign: e.target.value })}
                  className="block w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500">
                  <option value="">All Campaigns</option>
                  {campaigns.map((c) => (
                    <option key={c.campaign_id} value={c.campaign_code}>{c.name}</option>
                  ))}
                </select>
              </div>
              <div className="flex-1 min-w-[200px]">
                <label className="block text-sm font-medium text-gray-700 mb-1">Status</label>
                <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })}
                  className="block w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500">
                  <option value="">All Status</option>
                  <option value="verified">Verified</option>
                  <option value="pending">Pending</option>
                  <option value="rejected">Rejected</option>
                  <option value="flagged">Flagged</option>
                </select>
              </div>
              <ReportDownloadButtons basePath="/api/photos/locations/export"
                filename={'trustcapture-map-' + (selection.vendorId || 'all') + '-' + selection.start + '-' + selection.end}
                params={{...reportParams(selection),campaign_code:filters.campaign || undefined,status_filter:filters.status || undefined}}
                disabled={loading || !!error || !validSelection(selection)} />

            </div>
            <div className="mt-4 text-sm text-gray-600">
              {filteredPhotos.length} matching locations
            </div>
          </div>

          {loading ? (
            <div className="bg-white shadow rounded-lg p-6">
              <p className="text-gray-500 text-center py-8">Loading map data...</p>
            </div>
          ) : filteredPhotos.length === 0 ? (
            <div className="bg-white shadow rounded-lg p-6">
              <p className="text-gray-500 text-center py-8">No photo locations available.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              {/* Leaflet Map */}
              <div className="lg:col-span-2">
                <div className="bg-white shadow rounded-lg overflow-hidden">
                  <MapContainer center={center} zoom={13} style={{ height: '600px', width: '100%' }} scrollWheelZoom={true}>
                    <TileLayer
                      attribution={'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}
                      url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                    />
                    <FlyToLocation photo={selectedPhoto} />
                    {/* Route polyline connecting photos chronologically */}
                    {selection.vendorId && filteredPhotos.length > 1 && (
                      <Polyline
                        positions={filteredPhotos
                          .filter(p => p.latitude && p.longitude && p.latitude !== 0)
                          .sort((a, b) => (a.captured_at || '').localeCompare(b.captured_at || ''))
                          .map(p => [p.latitude, p.longitude] as [number, number])}
                        pathOptions={{ color: '#3b82f6', weight: 2, opacity: 0.6, dashArray: '5, 10' }}
                      />
                    )}
                    {filteredPhotos.map((photo) => (
                      <CircleMarker
                        key={photo.photo_id}
                        center={[photo.latitude, photo.longitude]}
                        radius={10}
                        pathOptions={{ color: getStatusColor(photo.verification_status), fillColor: getStatusColor(photo.verification_status), fillOpacity: 0.7 }}
                        eventHandlers={{ click: () => setSelectedPhoto(photo) }}
                      >
                        <Popup>
                          <div className="text-sm">
                            <p className="font-semibold">{photo.campaign_name || 'Unknown Campaign'}</p>
                            <p className="text-gray-600">{photo.vendor_name || 'Unknown Vendor'}</p>
                            <p>Status: <span className="font-medium">{photo.verification_status}</span></p>
                            <p>Confidence: {((photo.confidence || 0) * 100).toFixed(0)}%</p>
                            {photo.flags && photo.flags.length > 0 && (
                              <div className="mt-1">
                                <p className="font-medium text-red-600">Rejection Reasons:</p>
                                <ul className="list-disc list-inside text-xs">
                                  {photo.flags.map((flag: string, i: number) => <li key={i}>{flag}</li>)}
                                </ul>
                              </div>
                            )}
                            <p className="text-xs text-gray-400 mt-1">{formatDate(photo.captured_at)}</p>
                            {photo.thumbnail_url && (
                              <img src={photo.thumbnail_url} alt="Photo" className="mt-2 w-32 h-24 object-cover rounded" />
                            )}
                          </div>
                        </Popup>
                      </CircleMarker>
                    ))}
                  </MapContainer>
                </div>
              </div>

              {/* Location List */}
              <div className="lg:col-span-1">
                <div className="bg-white shadow rounded-lg p-6">
                  <h3 className="text-lg font-medium text-gray-900 mb-4">Photo Locations</h3>
                  <div className="space-y-3 max-h-[550px] overflow-y-auto">
                    {filteredPhotos.map((photo) => (
                      <button key={photo.photo_id} onClick={() => setSelectedPhoto(photo)}
                        className={`w-full text-left p-3 rounded-lg border transition ${
                          selectedPhoto?.photo_id === photo.photo_id ? 'border-blue-500 bg-blue-50' : 'border-gray-200 hover:border-gray-300'
                        }`}>
                        <div className="flex items-start space-x-3">
                          <div className={`w-3 h-3 rounded-full mt-1 ${getStatusDotClass(photo.verification_status)}`} />
                          <div className="flex-1 min-w-0">
                            <p className="text-sm font-medium text-gray-900 truncate">{photo.campaign_name || 'Unknown'}</p>
                            <p className="text-xs text-gray-500 truncate">{photo.vendor_name || 'Unknown'}</p>
                            <p className="text-xs text-gray-400 mt-1 font-mono">
                              {(photo.latitude ?? 0).toFixed(6)}, {(photo.longitude ?? 0).toFixed(6)}
                            </p>
                            <p className="text-xs text-gray-400">{formatDate(photo.captured_at)}</p>
                            {photo.flags && photo.flags.length > 0 && (
                              <div className="mt-1 flex flex-wrap gap-1">
                                {photo.flags.map((flag: string, i: number) => (
                                  <span key={i} className="inline-block px-1.5 py-0.5 text-xs bg-red-100 text-red-700 rounded">{flag}</span>
                                ))}
                              </div>
                            )}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Legend */}
          <div className="mt-6 bg-white shadow rounded-lg p-6">
            <h3 className="text-sm font-medium text-gray-900 mb-3">Legend</h3>
            <div className="flex flex-wrap gap-4">
              <div className="flex items-center">
                <div className="w-4 h-4 rounded-full bg-green-500 mr-2" />
                <span className="text-sm text-gray-600">Verified</span>
              </div>
              <div className="flex items-center">
                <div className="w-4 h-4 rounded-full bg-yellow-500 mr-2" />
                <span className="text-sm text-gray-600">Pending</span>
              </div>
              <div className="flex items-center">
                <div className="w-4 h-4 rounded-full bg-red-500 mr-2" />
                <span className="text-sm text-gray-600">Failed / Rejected</span>
              </div>
            </div>
          </div>
        </div>
      </main>
    </div>
  )
}
