import os, dotenv

dotenv.load_dotenv('C:/Users/Vill3/Desktop/kalshi-ai-trader/.env')
with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/.env', 'r', encoding='utf-8') as f:
    for line in f:
        if any(k in line for k in ['GEMINI', 'SPORTS']):
            print(line.strip())
