import os

for root, dirs, files in os.walk(r'C:\Users\Vill3\Desktop\kalshi-ai-trader'):
    if 'routes.py' in files:
        print("Found routes.py at:", os.path.join(root, 'routes.py'))
