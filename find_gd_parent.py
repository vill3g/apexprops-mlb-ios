import sys

path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

idx = text.find('gd-head')
sys.stdout.buffer.write(text[idx-600:idx+300].encode('utf-8'))
