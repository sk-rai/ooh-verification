import { useState, useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import Navigation from '../../components/Navigation';
import PhotoMap from '../../components/Map/PhotoMap';
import api from '../../services/api';
import { VendorDateFilters, ReportDownloadButtons, defaultSelection, reportParams, validSelection, type ReportSelection } from '../../components/ReportFilterControls';

interface PhotoLocation {
  id: string;
  photo_id: string;
  campaign_name: string;
  campaign_code: string;
  vendor_name: string;
  vendor_id: string;
  latitude: number;
  longitude: number;
  verification_status: string;
  confidence_score: number;
  captured_at: string;
  thumbnail_url?: string;
  distance_from_expected?: number;
}

interface CampaignLocation {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  verification_radius_meters: number;
}

interface Campaign {
  campaign_id: string;
  campaign_code: string;
  name: string;
}

export default function MapViewEnhanced() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  
  const [photos, setPhotos] = useState<PhotoLocation[]>([]);
  const [campaignLocations, setCampaignLocations] = useState<CampaignLocation[]>([]);
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selectedPhoto, setSelectedPhoto] = useState<PhotoLocation | null>(null);
  
  const [filters, setFilters] = useState({
    campaign: searchParams.get('campaign') || '',
    status: searchParams.get('status') || '',
    vendor: searchParams.get('vendor') || '',
    dateFrom: searchParams.get('dateFrom') || defaultSelection().start,
    dateTo: searchParams.get('dateTo') || defaultSelection().end,
  });

  const selection: ReportSelection = {start:filters.dateFrom,end:filters.dateTo,vendorId:filters.vendor};
  useEffect(() => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key,value]) => { if (value) params.set(key,value); });
    setSearchParams(params);
    const controller=new AbortController();
    setPhotos([]); setSelectedPhoto(null); setError('');
    if (!validSelection(selection)) { setLoading(false); return () => controller.abort(); }
    setLoading(true);
    Promise.all([
      api.get('/api/photos/locations',{params:{...reportParams(selection),campaign_code:filters.campaign || undefined,status_filter:filters.status || undefined},signal:controller.signal}),
      api.get('/api/campaigns',{params:{limit:1000},signal:controller.signal})
    ]).then(([photosRes,campaignsRes]) => {
      if (controller.signal.aborted) return;
      setPhotos((photosRes.data.features || []).map((f:any) => ({
        id:f.properties.photo_id,photo_id:f.properties.photo_id,campaign_name:f.properties.campaign_name,
        campaign_code:f.properties.campaign_code,vendor_id:f.properties.vendor_id,vendor_name:f.properties.vendor_name,
        latitude:f.geometry.coordinates[1],longitude:f.geometry.coordinates[0],
        verification_status:f.properties.status,confidence_score:f.properties.confidence,
        captured_at:f.properties.captured_at,thumbnail_url:f.properties.thumbnail_url,
      })));
      setCampaigns(campaignsRes.data.campaigns || []);
    }).catch(() => { if (!controller.signal.aborted) setError('Failed to load selected map locations.'); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  },[filters]);

  const fetchCampaignLocations = async (campaignCode: string) => {
    try {
      const campaign = campaigns.find(c => c.campaign_code === campaignCode);
      if (!campaign) return;

      const response = await api.get(`/api/campaigns/${campaign.campaign_id}/locations`);
      setCampaignLocations(response.data);
    } catch (err) {
      console.error('Failed to load campaign locations:', err);
    }
  };

  useEffect(() => {
    if (filters.campaign && campaigns.length > 0) {
      fetchCampaignLocations(filters.campaign);
    } else {
      setCampaignLocations([]);
    }
  }, [filters.campaign, campaigns]);

  const filteredPhotos = photos;

  const handlePhotoClick = (photo: PhotoLocation) => {
    setSelectedPhoto(photo);
    // Optionally navigate to photo details
    // navigate(`/dashboard/photos/${photo.photo_id}`);
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'verified':
        return 'bg-green-500';
      case 'flagged':
        return 'bg-yellow-500';
      case 'rejected':
        return 'bg-red-500';
      default:
        return 'bg-gray-500';
    }
  };


  return (
    <div className="min-h-screen bg-gray-100">
      <Navigation />

      <main className="max-w-7xl mx-auto py-6 sm:px-6 lg:px-8">
        <div className="px-4 py-6 sm:px-0">
          {/* Header */}
          <div className="mb-6">
            <h2 className="text-2xl font-bold text-gray-900">Interactive Map View</h2>
            <p className="text-gray-600 mt-1">Visualize photo locations with clustering and filters</p>
          </div>

          {error && (
            <div className="mb-4 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded">
              {error}
            </div>
          )}

          {/* Filters */}
          <div className="bg-white shadow rounded-lg p-6 mb-6 space-y-4">
            <VendorDateFilters value={selection} onChange={value => setFilters({...filters,vendor:value.vendorId,dateFrom:value.start,dateTo:value.end})} />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">Campaign</label>
                <select
                  value={filters.campaign}
                  onChange={(e) => setFilters({ ...filters, campaign: e.target.value })}
                  className="block w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500"
                >
                  <option value="">All Campaigns</option>
                  {campaigns.map((c) => (
                    <option key={c.campaign_id} value={c.campaign_code}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">Status</label>
                <select
                  value={filters.status}
                  onChange={(e) => setFilters({ ...filters, status: e.target.value })}
                  className="block w-full rounded-md border-gray-300 shadow-sm focus:border-blue-500 focus:ring-blue-500"
                >
                  <option value="">All Status</option>
                  <option value="verified">Verified</option>
                  <option value="flagged">Flagged</option>
                  <option value="rejected">Rejected</option>
                  <option value="pending">Pending</option>
                </select>
              </div>

            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm text-gray-600">{filteredPhotos.length} matching locations</div>
              <button onClick={() => {const defaults=defaultSelection();setFilters({campaign:'',status:'',vendor:'',dateFrom:defaults.start,dateTo:defaults.end})}}
                className="px-4 py-2 bg-gray-100 rounded-md">Reset filters</button>
              <ReportDownloadButtons basePath="/api/photos/locations/export"
                filename={'trustcapture-map-' + (selection.vendorId || 'all') + '-' + selection.start + '-' + selection.end}
                params={{...reportParams(selection),campaign_code:filters.campaign || undefined,status_filter:filters.status || undefined}}
                disabled={loading || !!error || !validSelection(selection)} />
            </div>
          </div>

          {loading ? (
            <div className="bg-white shadow rounded-lg p-6">
              <div className="flex items-center justify-center py-12">
                <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-500"></div>
              </div>
            </div>
          ) : filteredPhotos.length === 0 ? (
            <div className="bg-white shadow rounded-lg p-6">
              <p className="text-gray-500 text-center py-8">
                No photos match the selected filters.
              </p>
            </div>
          ) : (
            <div className="bg-white shadow rounded-lg overflow-hidden" style={{ height: '600px' }}>
              <PhotoMap
                photos={filteredPhotos}
                campaignLocations={campaignLocations}
                onPhotoClick={handlePhotoClick as any}
              />
            </div>
          )}

          {/* Selected Photo Details */}
          {selectedPhoto && (
            <div className="mt-6 bg-white shadow rounded-lg p-6">
              <h3 className="text-lg font-medium text-gray-900 mb-4">Selected Photo</h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {selectedPhoto.thumbnail_url && (
                  <div>
                    <img
                      src={selectedPhoto.thumbnail_url}
                      alt="Selected photo"
                      className="w-full h-64 object-cover rounded-lg"
                    />
                  </div>
                )}
                <div className="space-y-3">
                  <div>
                    <span className="text-sm font-medium text-gray-700">Campaign:</span>
                    <p className="text-sm text-gray-900">{selectedPhoto.campaign_name}</p>
                  </div>
                  <div>
                    <span className="text-sm font-medium text-gray-700">Vendor:</span>
                    <p className="text-sm text-gray-900">{selectedPhoto.vendor_name}</p>
                  </div>
                  <div>
                    <span className="text-sm font-medium text-gray-700">Status:</span>
                    <span className={`ml-2 px-2 py-1 text-xs rounded ${getStatusColor(selectedPhoto.verification_status)} text-white`}>
                      {selectedPhoto.verification_status}
                    </span>
                  </div>
                  <div>
                    <span className="text-sm font-medium text-gray-700">Confidence Score:</span>
                    <p className="text-sm text-gray-900">{selectedPhoto.confidence_score}%</p>
                  </div>
                  <div>
                    <span className="text-sm font-medium text-gray-700">Captured:</span>
                    <p className="text-sm text-gray-900">{new Date(selectedPhoto.captured_at).toLocaleString()}</p>
                  </div>
                  <div>
                    <span className="text-sm font-medium text-gray-700">Location:</span>
                    <p className="text-sm text-gray-900 font-mono">
                      {selectedPhoto.latitude.toFixed(6)}, {selectedPhoto.longitude.toFixed(6)}
                    </p>
                  </div>
                  {selectedPhoto.distance_from_expected !== undefined && (
                    <div>
                      <span className="text-sm font-medium text-gray-700">Distance from Expected:</span>
                      <p className="text-sm text-gray-900">{selectedPhoto.distance_from_expected.toFixed(0)}m</p>
                    </div>
                  )}
                  <button
                    onClick={() => navigate(`/dashboard/photos/${selectedPhoto.photo_id}`)}
                    className="mt-4 w-full px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700"
                  >
                    View Full Details
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
