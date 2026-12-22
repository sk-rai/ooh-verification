"""Campaign PDF renderer used by direct and queued exports."""
from app.services.report_exports import evidence_pdf

class PDFGenerator:
    def generate_campaign_report(self, campaign_data, statistics, chart_images=None):
        return evidence_pdf(
            statistics["report_rows"], None, None,
            title=f"TrustCapture - {campaign_data['name']}",
            period=f"Campaign: {campaign_data.get('campaign_code', campaign_data.get('code', ''))} | {statistics.get('report_period', 'All recorded media')}",
        )
