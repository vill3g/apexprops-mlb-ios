import backend.sports_engine.native_client as nc
import inspect

src = inspect.getsource(nc.simulate_nfl_matchup)
with open("sim_nfl_matchup.txt", "w", encoding="utf-8") as f:
    f.write(src)
print("Wrote sim_nfl_matchup.txt")
