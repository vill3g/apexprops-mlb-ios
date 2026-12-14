with open('static/saas_dashboard.html', encoding='utf-8') as f:
    text = f.read()

idx = text.find('id="pb-donut"')
idx_start = text.rfind('<div class="flex flex-col md:flex-row items-center gap-6 pt-2">', 0, idx)
idx_end = text.find('<!-- Category Filter Pills', idx)
print("idx_start:", idx_start, "idx_end:", idx_end)
print(repr(text[idx_start:idx_end]))
