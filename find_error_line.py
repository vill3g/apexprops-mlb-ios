
with open('C:/Users/Vill3/.gemini/antigravity/brain/452da265-3211-40e4-a21f-974cbad40b0f/scratch/reconstruct_v3/saas_dashboard.html', 'r', encoding='utf-8') as f:
    text = f.read()

altStart = text.find('CRYPTO UNIVERSE ONLY: 5-Human Trading Floor Canvas Engine')
scriptStart = text.find('<script>', altStart)
scriptEnd = text.find('</script>', scriptStart)
code = text[scriptStart+8:scriptEnd]

with open('temp_crypto_floor.js', 'w', encoding='utf-8') as f:
    f.write(code)
