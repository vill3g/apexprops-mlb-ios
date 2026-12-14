import json
log_path = r'C:\Users\Vill3\.gemini\antigravity\brain\f9732238-5384-4f24-8075-ded12557e9eb\.system_generated\logs\transcript.jsonl'
with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
    for line in f:
        obj = json.loads(line)
        idx = obj.get('step_index', 0)
        if 187511 <= idx <= 187540:
            print(f'=== Step {idx} ({obj.get("type")}) ===')
            content = str(obj.get('content', ''))
            print(content[:300])
            if 'tool_calls' in obj:
                print('Tools:', [tc.get('name') for tc in obj['tool_calls']])
