import sys

path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# Let's find all occurrences of gemini-live-dossier-card
indices = [i for i in range(len(text)) if text.startswith('gemini-live-dossier-card', i)]
print("Indices:", indices)
for idx in indices:
    print("--- AT", idx, "---")
    sys.stdout.buffer.write(text[max(0, idx-40):min(len(text), idx+120)].encode('utf-8'))
    print()
