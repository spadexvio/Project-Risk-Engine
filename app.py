# --- TAB 4 (BATCH): 3-STATE REGIME SELECTOR, COMPLIANCE GATE BANNER, CAP-TIER INFOGRAPHIC & TABULAR AUDIT PDF ---
        with tab4:
            st.subheader(f"🛡️ SEBI Compliance & Cohort Audit Export — {foc['cid']} ({foc['cname']} | {foc['rtier']})")

            # --- 3-STATE SEBI REGULATORY REGIME SELECTOR (BATCH COHORT) ---
            b_regime_options = [
                "Current Regime (Active through 31 Mar 2027)",
                "2027 Transition Preview (Effective 1 Apr 2027)",
                "Custom Override (Client Mandate)",
            ]
            b_selected_regime = st.radio(
                "Select Active SEBI Regulatory Regime",
                options=b_regime_options,
                index=0,
                horizontal=True,
                key="batch_sebi_regime_selector",
            )
            b_is_custom_regime = b_selected_regime.startswith("Custom Override")
            b_is_2027_regime = b_selected_regime.startswith("2027 Transition")

            if b_is_2027_regime:
                st.info("📌 **2027 Transition Preview Active (Effective 1 Apr 2027):** Stricter forward-looking SEBI (Portfolio Managers) Regulations guardrails synced to this client's Risk Tier. Switch to **Custom Override** to tune manually.")
            elif b_is_custom_regime:
                st.warning("⚙️ **Custom Override Active:** You may freely adjust all concentration, liquidity, and suitability caps below for this cohort account. Please log an override reason code for the audit record.")
            else:
                st.success("✅ **Current Regime Active (Through 31 Mar 2027):** Standard in-force SEBI PMS & RIA pre-trade guardrails synced to this client's Risk Tier. Switch to **2027 Transition Preview** to compare upcoming changes or **Custom Override** to customize.")

            b_profile_defaults_current = {
                "Conservative": {"vol": 15.0, "cvar": 10.0, "dd": 12.0, "stk": 12.0, "sec": 30.0, "sc": 10.0, "min_c": 2.0, "max_c": 25.0},
                "Moderate": {"vol": 24.0, "cvar": 16.0, "dd": 20.0, "stk": 15.0, "sec": 40.0, "sc": 25.0, "min_c": 2.0, "max_c": 25.0},
                "Aggressive": {"vol": 34.0, "cvar": 24.0, "dd": 30.0, "stk": 20.0, "sec": 50.0, "sc": 45.0, "min_c": 2.0, "max_c": 25.0},
            }
            b_profile_defaults_2027 = {
                "Conservative": {"vol": 12.0, "cvar": 8.0, "dd": 10.0, "stk": 10.0, "sec": 25.0, "sc": 5.0, "min_c": 5.0, "max_c": 20.0},
                "Moderate": {"vol": 20.0, "cvar": 13.0, "dd": 16.0, "stk": 12.0, "sec": 35.0, "sc": 15.0, "min_c": 5.0, "max_c": 20.0},
                "Aggressive": {"vol": 28.0, "cvar": 20.0, "dd": 25.0, "stk": 15.0, "sec": 40.0, "sc": 30.0, "min_c": 5.0, "max_c": 20.0},
            }
            b_p_def = (b_profile_defaults_2027 if b_is_2027_regime else b_profile_defaults_current).get(
                foc["rtier"],
                b_profile_defaults_2027["Moderate"] if b_is_2027_regime else b_profile_defaults_current["Moderate"],
            )

            # Sync session state when switching regimes or cohort clients (unless Custom Override is active)
            b_regime_sig = f"{b_selected_regime}|{foc['cid']}|{foc['rtier']}"
            if st.session_state.get("_b_last_regime_sig") != b_regime_sig:
                if not b_is_custom_regime:
                    st.session_state["b_lim_stock_cap"] = float(b_p_def["stk"])
                    st.session_state["b_lim_vol_cap"] = float(b_p_def["vol"])
                    st.session_state["b_lim_sector_cap"] = float(b_p_def["sec"])
                    st.session_state["b_lim_cvar_cap"] = float(b_p_def["cvar"])
                    st.session_state["b_lim_smallcap_cap"] = float(b_p_def["sc"])
                    st.session_state["b_lim_dd_cap"] = float(b_p_def["dd"])
                    st.session_state["b_lim_min_cash"] = float(b_p_def["min_c"])
                    st.session_state["b_lim_max_cash"] = float(b_p_def["max_c"])
                st.session_state["_b_last_regime_sig"] = b_regime_sig

            st.markdown("#### 1️⃣ Mandate Constraints, Market-Cap Guardrails & Restricted Watchlist")
            bmc1, bmc2, bmc3, bmc4 = st.columns(4)
            with bmc1:
                b_stock_cap_pct = st.number_input("Single-Stock Concentration Cap (%)", min_value=2.0, max_value=100.0, value=float(b_p_def["stk"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_stock_cap")
                b_vol_cap_pct = st.number_input("Suitability Max Volatility (% p.a.)", min_value=5.0, max_value=80.0, value=float(b_p_def["vol"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_vol_cap")
            with bmc2:
                b_sector_cap_pct = st.number_input("Sector Exposure Cap (%)", min_value=5.0, max_value=100.0, value=float(b_p_def["sec"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_sector_cap")
                b_cvar_cap_pct = st.number_input("Suitability Max CVaR (% Horizon)", min_value=1.0, max_value=60.0, value=float(b_p_def["cvar"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_cvar_cap")
            with bmc3:
                b_smallcap_cap_pct = st.number_input("Max Small-Cap Tilt (%)", min_value=0.0, max_value=100.0, value=float(b_p_def["sc"]), step=2.0, disabled=not b_is_custom_regime, key="b_lim_smallcap_cap")
                b_max_dd_cap_pct = st.number_input("Suitability Max Drawdown Cap (%)", min_value=5.0, max_value=80.0, value=float(b_p_def["dd"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_dd_cap")
            with bmc4:
                b_min_cash_pct = st.number_input("Liquid Cash Floor (%)", min_value=0.0, max_value=50.0, value=float(b_p_def["min_c"]), step=0.5, disabled=not b_is_custom_regime, key="b_lim_min_cash")
                b_max_cash_pct = st.number_input("Idle Cash Ceiling (%)", min_value=5.0, max_value=100.0, value=float(b_p_def["max_c"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_max_cash")

            b_custom_override_reason = ""
            if b_is_custom_regime:
                b_custom_override_reason = st.text_input(
                    "Override Reason Code / Approver Note (Required for Custom Mandate Audit)",
                    value=f"COHORT-OVERRIDE-{foc['cid']} (Principal Officer Sandbox Review)",
                    key=f"b_custom_override_reason_{foc['cid']}",
                )

            b_restricted_input = st.text_input(
                "Restricted / Associate / Promoter Watchlist Tickers (comma-separated)",
                value=", ".join(DEFAULT_RESTRICTED_LIST),
                key="batch_restricted_watchlist_input",
            )
            b_restricted_set = {x.strip().upper().replace(".NS", "").replace(".BO", "") for x in b_restricted_input.split(",") if x.strip()}
            b_restricted_hits = [bt for i, bt in enumerate(valid_b_bt) if bt in b_restricted_set and foc["p_wts"][i] > 1e-6]

            st.markdown("#### 2️⃣ & 3️⃣ Timestamped Investment Decision & Suitability Rationale Record")
            b_rat = st.text_area("Suitability Rationale", value=foc["rationale"], key=f"b_rat_{foc['cid']}")

            b_cap_labels = [classify_market_cap(bt) for bt in valid_b_bt]
            b_smallcap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Small-Cap"))
            b_midcap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Mid-Cap"))
            b_largecap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Large-Cap"))
            b_cash_wt = max(0.0, (1.0 - float(foc["p_wts"].sum())) * 100.0)

            b_sec_series_pre = pd.Series(foc["c_wts"], index=[ticker_to_sector.get(bt, "Other") for bt in valid_b_bt])
            b_sec_series = pd.Series(foc["p_wts"], index=[ticker_to_sector.get(bt, "Other") for bt in valid_b_bt])
            b_pre_max_sec = float(b_sec_series_pre.groupby(level=0).sum().max() * 100.0) if not b_sec_series_pre.empty else 0.0
            b_max_sec = float(b_sec_series.groupby(level=0).sum().max() * 100.0) if not b_sec_series.empty else 0.0

            b_gate = evaluate_mandate_gate(
                post_vol_pct=foc["m_post"]["ann_vol"],
                post_cvar_pct=foc["m_post"]["hist_cvar"],
                post_max_dd_pct=foc["m_post"]["max_dd"],
                max_stock_wt_pct=float(foc["p_wts"].max() * 100.0) if len(foc["p_wts"]) else 0.0,
                max_sector_wt_pct=b_max_sec,
                smallcap_wt_pct=b_smallcap_wt,
                cash_wt_pct=b_cash_wt,
                restricted_hits=b_restricted_hits,
                vol_cap_pct=b_vol_cap_pct,
                cvar_cap_pct=b_cvar_cap_pct,
                max_dd_cap_pct=b_max_dd_cap_pct,
                stock_cap_pct=b_stock_cap_pct,
                sector_cap_pct=b_sector_cap_pct,
                smallcap_cap_pct=b_smallcap_cap_pct,
                min_cash_pct=b_min_cash_pct,
                max_cash_pct=b_max_cash_pct,
                rationale_text=b_rat,
                turnover_pct=foc["turn_pct"],
            )

            b_strip_cls = "gate-pass" if b_gate["status"] == "Pass" else ("gate-warn" if b_gate["status"] == "Warning" else "gate-breach")
            b_badge_icon = "🟢 SUITABILITY & MANDATE PASS" if b_gate["status"] == "Pass" else ("🟡 WARNING" if b_gate["status"] == "Warning" else "🔴 MANDATE BREACH")
            b_issues_txt = " | ".join(b_gate["breaches"] + b_gate["warnings"]) if (b_gate["breaches"] or b_gate["warnings"]) else "All SEBI PMS/RIA cohort guardrails pass."

            st.markdown(
                f"""<div class="gate-strip {b_strip_cls}">
                    <b>Cohort Account Verdict: {b_badge_icon}</b> &nbsp;•&nbsp;
                    <b>Regime:</b> {b_selected_regime} &nbsp;•&nbsp;
                    <b>Breaches:</b> {len(b_gate['breaches'])} &nbsp;•&nbsp; <b>Warnings:</b> {len(b_gate['warnings'])}<br/>
                    <span>{b_issues_txt}</span>
                </div>""",
                unsafe_allow_html=True,
            )

            bg_1, bg_2 = st.columns([1.1, 1.9])
            with bg_1:
                b_cap_df = pd.DataFrame({
                    "Segment": ["Large-Cap", "Mid-Cap", "Small-Cap", "Liquid Cash"],
                    "Allocation (%)": [b_largecap_wt, b_midcap_wt, b_smallcap_wt, b_cash_wt],
                })
                fig_bcap = px.bar(
                    b_cap_df,
                    x="Segment",
                    y="Allocation (%)",
                    color="Segment",
                    title=f"Market-Cap & Cash Guardrail — {foc['cid']}",
                    color_discrete_sequence=["#1A2B4C", "#2563EB", "#F59E0B", "#16A34A"],
                )
                fig_bcap.update_layout(height=280, showlegend=False, margin=dict(l=10, r=10, t=35, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_bcap, use_container_width=True, config=CHART_CONFIG)

            with bg_2:
                b_checks_sorted = b_gate["checks_df"].copy()
                b_status_rank = {"BREACHED": 0, "WARNING": 1, "PASS": 2}
                b_checks_sorted["_rank"] = b_checks_sorted["Status"].map(b_status_rank).fillna(3)
                b_checks_sorted = b_checks_sorted.sort_values(by=["_rank", "Category"]).drop(columns=["_rank"])
                st.dataframe(b_checks_sorted, use_container_width=True, hide_index=True)

            b_alloc_pdf_rows = [
                [
                    valid_b_bt[j],
                    ticker_to_sector.get(valid_b_bt[j], "Other"),
                    f"{foc['c_wts'][j] * 100.0:.2f}%",
                    f"{foc['p_wts'][j] * 100.0:.2f}%",
                    f"{(foc['p_wts'][j] - foc['c_wts'][j]) * 100.0:+.2f}%",
                    "BUY" if foc["notional"][j] > 1.0 else ("SELL" if foc["notional"][j] < -1.0 else "HOLD"),
                ]
                for j in range(len(valid_b_bt))
                if (foc["c_wts"][j] > 1e-6 or foc["p_wts"][j] > 1e-6)
            ]

            b_reg_note = f"SANDBOX / NON-BINDING | {b_selected_regime}"
            if b_is_custom_regime and b_custom_override_reason.strip():
                b_reg_note += f" | Override: {b_custom_override_reason.strip()}"

            b_pdf = build_audit_packet_pdf(
                entity_type=entity_type,
                workspace_mode=workspace_mode,
                exchange=exchange,
                currency=currency,
                client_label=f"{foc['cid']} ({foc['cname']} - {foc['rtier']})",
                reg_no=b_reg_note,
                officer_or_advisor=entity_type,
                mandate_limits={
                    "vol_cap": float(b_vol_cap_pct),
                    "cvar_cap": float(b_cvar_cap_pct),
                    "stock_cap": float(b_stock_cap_pct),
                    "sector_cap": float(b_sector_cap_pct),
                    "smallcap_cap": float(b_smallcap_cap_pct),
                },
                diff_summary={
                    "turnover_pct": foc["turn_pct"],
                    "friction_cost": foc["tot_fric"],
                    "tax_impact": 0.0,
                    "pre_alpha_pct": b_pre_alpha,
                    "alpha_pct": b_post_alpha,
                    "benchmark_name": b_bm_choice,
                    "pre_vol": foc["m_pre"]["ann_vol"],
                    "post_vol": foc["m_post"]["ann_vol"],
                    "pre_cvar": foc["m_pre"]["hist_cvar"],
                    "post_cvar": foc["m_post"]["hist_cvar"],
                    "pre_max_stock": float(foc["c_wts"].max() * 100.0) if len(foc["c_wts"]) else 0.0,
                    "post_max_stock": float(foc["p_wts"].max() * 100.0) if len(foc["p_wts"]) else 0.0,
                    "pre_max_sector": b_pre_max_sec,
                    "post_max_sector": b_max_sec,
                },
                gate_result=b_gate,
                rationale_text=b_rat,
                timestamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                allocation_rows=b_alloc_pdf_rows,
            )
            st.download_button(
                label="📄 1-Click Download: Cohort SEBI Audit Report (PDF)",
                data=b_pdf,
                file_name=f"FolioLyn_Cohort_Audit_{foc['cid']}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
                mime="application/pdf",
                type="primary",
                key="dl_batch_audit_pdf",
            )
