"""Optional report text based solely on BBA's persisted qualified evidence."""
import argparse
import json
import os
from pathlib import Path


def main(argv=None):
    from badminton_data_process._vendor.wfbarnet.utils.report_generation import (
        OpenAICompatibleReportApiClient, ReportGenerationRequest,
    )
    parser = argparse.ArgumentParser(description='Request optional AI review of an existing BBA report.')
    parser.add_argument('report', type=Path, help='BBA webui_report.json or extended summary JSON')
    parser.add_argument('--endpoint', required=True, help='OpenAI-compatible chat/completions endpoint')
    parser.add_argument('--model', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    data = json.loads(args.report.read_text(encoding='utf-8'))
    request = ReportGenerationRequest.from_rally_record(
        data, prompt='仅依据给定数据复盘。not_eligible、空值、experimental 必须明确保留；'
        '不能把候选当确认击球/落点，不能把投影速度当真实球速，不能补造训练评分。',
    )
    client = OpenAICompatibleReportApiClient(args.endpoint, model=args.model,
                                            api_key=os.environ.get('BBA_REPORT_API_KEY'))
    response = dict(client.generate(request))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'qualification': 'ai_generated_unverified',
                                      'source': str(args.report), 'response': response},
                                     ensure_ascii=False, indent=2), encoding='utf-8')
    print(args.output)
    return 0
