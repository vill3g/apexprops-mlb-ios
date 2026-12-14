gate_path = 'C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/gemini_15m_gate.py'
with open(gate_path, 'r', encoding='utf-8') as f:
    code = f.read()

# Replace chart_snapshot_renderer with live_chart_vision
target = """                    try:

                        chart_snap = render_gemini_chart_snapshot(

                            asset=asset, ticker=interval_id, strike=strike, spot=spot,

                            sec_elapsed=sec_elapsed, df_15m=df_ind

                        )

                        visual_intel = scan_chart_geometry_with_gemini(

                            asset=asset, interval_id=interval_id, chart_snapshot=chart_snap,

                            strike=strike, spot=spot, sec_elapsed=sec_elapsed, df_15m=df_ind

                        )

                        dossier["gemini_visual_intelligence"] = visual_intel

                    except Exception as e_vis:"""

replacement = """                    try:
                        from backend.btc.live_chart_vision import render_live_multi_layer_chart_canvas
                        
                        # Extract orderbook depth for heatmap walls if available
                        ob_data = dossier.get("orderbook") or dossier.get("microstructure_orderbook_walls") or {}
                        
                        live_vis_res = render_live_multi_layer_chart_canvas(
                            asset=asset,
                            interval_id=interval_id,
                            df_15m=df_ind,
                            spot_price=spot,
                            strike_price=strike,
                            df_1m=None,
                            orderbook_data=ob_data,
                            sec_elapsed=sec_elapsed,
                        )
                        
                        chart_snap = {
                            "base64_data": live_vis_res.get("base64_png", ""),
                            "mime_type": "image/png"
                        } if live_vis_res.get("available") else None
                        
                        visual_intel = {
                            "available": live_vis_res.get("available", False),
                            "visual_summary": live_vis_res.get("visual_summary", ""),
                            "optical_flow_velocity": live_vis_res.get("optical_flow_velocity", 0.0),
                            "wall_absorption_bias": live_vis_res.get("wall_absorption_bias", "NEUTRAL"),
                            "sdf_distance_px": live_vis_res.get("sdf_distance_px", 0.0),
                            "chart_structure": live_vis_res.get("chart_structure", "RANGE_BOUND"),
                            "render_latency_ms": live_vis_res.get("render_latency_ms", 0.0),
                        }
                        dossier["gemini_visual_intelligence"] = visual_intel
                    except Exception as e_vis:"""

if target in code:
    code = code.replace(target, replacement, 1)
    with open(gate_path, 'w', encoding='utf-8') as f:
        f.write(code)
    print("Hooked live_chart_vision directly into get_or_create_master_decision!")
else:
    print("Target not found, inspecting exact whitespace...")
    idx = code.find('chart_snap = render_gemini_chart_snapshot')
    print("Snippet around index:", repr(code[idx-50:idx+250]))
