#!/usr/bin/env python3
"""
Geographic Fragmentation Regression Analysis
Replicates the regression from GGPT_JIE_trade_now.do

Adapted for Python with updated time period: 2024 Jan - 2025 Nov
"""

import pandas as pd
import numpy as np
from pathlib import Path
import warnings
warnings.filterwarnings('ignore')

# Try importing regression packages
try:
    from linearmodels.panel import PanelOLS
    HAS_LINEARMODELS = True
except ImportError:
    HAS_LINEARMODELS = False
    print("Warning: linearmodels not available. Will use alternative methods.")

try:
    from pyhdfe import solve
    HAS_PYHDFE = True
except ImportError:
    HAS_PYHDFE = False
    print("Warning: pyhdfe not available. Will use alternative methods.")

try:
    import statsmodels.api as sm
    from statsmodels.discrete.discrete_model import Poisson
    HAS_STATSMODELS = True
except ImportError:
    HAS_STATSMODELS = False
    print("Error: statsmodels required but not available.")


# Set up paths - script is in source/analysis/2. geo_frag/
BASE_DIR = Path(__file__).parent.parent.parent.parent  # Goes up to trade_diversion/
SOURCE_DATA_DIR = BASE_DIR / "source" / "data" / "2.geo_frag"
DERIVED_DATA_DIR = BASE_DIR / "derived" / "data" / "2.geo_frag"
DERIVED_DATA_DIR.mkdir(parents=True, exist_ok=True)

POST_CUTOFF = pd.Period("2025-01", freq="M")

print("=" * 80)
print("Geographic Fragmentation Regression Analysis")
print("=" * 80)


def load_bloc_data():
    """Load country bloc assignments (matches geo_frag_3.do)"""
    bloc_file = SOURCE_DATA_DIR / "blocs.dta"
    if not bloc_file.exists():
        raise FileNotFoundError(f"Bloc file not found: {bloc_file}")
    
    df_blocs = pd.read_stata(bloc_file)
    keep_cols = [
        "iso_rpt",
        "ae",
        "em",
        "lics",
        "asia",
        "ukr_2022",
        "Bloc_Modelling_4",
    ]
    df_blocs = df_blocs[[c for c in keep_cols if c in df_blocs.columns]].drop_duplicates()

    print(f"\n✓ Loaded bloc data: {len(df_blocs)} countries")
    print(f"  Columns: {list(df_blocs.columns)}")
    
    return df_blocs


def create_bloc_linkages(df_trade, df_blocs):
    """
    Merge bloc assignments on both reporter and partner countries (geo_frag_3.do logic)
    """
    print("\n" + "-" * 80)
    print("Creating bloc linkages...")
    print(f"  Trade data: {len(df_trade):,} rows")

    bloc_cols = [c for c in df_blocs.columns if c != "iso_rpt"]

    # Reporter merge
    df_trade = df_trade.merge(
        df_blocs.rename(columns={col: f"{col}_rpt" for col in bloc_cols}),
        on="iso_rpt",
        how="left",
    )
    print(f"    After reporter merge: {len(df_trade):,} rows")

    # Partner merge
    df_trade = df_trade.merge(
        df_blocs.rename(
            columns={"iso_rpt": "iso_ptn", **{col: f"{col}_ptn" for col in bloc_cols}}
        ),
        on="iso_ptn",
        how="left",
    )
    print(f"    After partner merge: {len(df_trade):,} rows")

    # Manual adjustments for ukr_2022 (matches do-file)
    if "ukr_2022_rpt" in df_trade.columns:
        df_trade.loc[df_trade["iso_rpt"].isin(["ABW", "KOS"]), "ukr_2022_rpt"] = 1
        df_trade.loc[df_trade["iso_rpt"].isin(["HKG", "MAC"]), "ukr_2022_rpt"] = 2
    if "ukr_2022_ptn" in df_trade.columns:
        df_trade.loc[df_trade["iso_ptn"].isin(["ABW", "KOS", "PRI"]), "ukr_2022_ptn"] = 1
        df_trade.loc[df_trade["iso_ptn"].isin(["HKG", "MAC", "WBG"]), "ukr_2022_ptn"] = 2

    print("✓ Bloc linkages created")
    return df_trade


def prepare_trade_data(df_trade):
    """
    Prepare trade data to mirror geo_frag_4.do (directed dyads):
      - create ym/monthly index
      - directed dyads via iso_rpt -> iso_ptn
      - collapse duplicates within dyad-month (average trade vars)
      - compute bloc link indicator linksCM3 and interactions
      - create identifiers for regressions
    """
    print("\n" + "-" * 80)
    print("Preparing trade data...")
    
    # Ensure year/month exist and are integers
    for col in ["year", "month"]:
        if col not in df_trade.columns:
            raise ValueError(f"Missing column {col} in trade data.")
        df_trade[col] = pd.to_numeric(df_trade[col], errors="coerce").astype("Int64")
    if df_trade["year"].isna().any() or df_trade["month"].isna().any():
        raise ValueError("Year or month missing after conversion.")

    # Create ym period and post indicator
    df_trade["ym"] = pd.PeriodIndex(year=df_trade["year"], month=df_trade["month"], freq="M")
    df_trade["post"] = (df_trade["ym"] >= POST_CUTOFF).astype(int)

    # Normalize ISO codes to uppercase strings
    df_trade["iso_rpt"] = df_trade["iso_rpt"].astype(str).str.upper()
    df_trade["iso_ptn"] = df_trade["iso_ptn"].astype(str).str.upper()

    # Ensure numeric codes for reporters/partners (use provided codes if available, else factorize)
    if "reportercode" in df_trade.columns:
        df_trade["reportercode"] = pd.to_numeric(df_trade["reportercode"], errors="coerce").astype("Int64")
    else:
        df_trade["reportercode"] = pd.Series(pd.NA, index=df_trade.index, dtype="Int64")
    missing_rpt = df_trade["reportercode"].isna()
    if missing_rpt.any():
        df_trade.loc[missing_rpt, "reportercode"] = (
            pd.factorize(df_trade.loc[missing_rpt, "iso_rpt"])[0] + 1
        )

    if "partnercode" in df_trade.columns:
        df_trade["partnercode"] = pd.to_numeric(df_trade["partnercode"], errors="coerce").astype("Int64")
    else:
        df_trade["partnercode"] = pd.Series(pd.NA, index=df_trade.index, dtype="Int64")
    missing_ptn = df_trade["partnercode"].isna()
    if missing_ptn.any():
        df_trade.loc[missing_ptn, "partnercode"] = (
            pd.factorize(df_trade.loc[missing_ptn, "iso_ptn"])[0] + 1
        )

    # Directed dyad identifier
    df_trade["dyad"] = pd.factorize(list(zip(df_trade["iso_rpt"], df_trade["iso_ptn"])))[0] + 1

    # Identify numeric trade columns to average (including total_trade)
    trade_cols = [
        c
        for c in df_trade.columns
        if c.startswith(("total_trade", "trade_", "imports_", "exports_"))
    ]
    for col in trade_cols:
        df_trade[col] = pd.to_numeric(df_trade[col], errors="coerce")

    keep_first_cols = [
        "year",
        "month",
        "iso_rpt",
        "iso_ptn",
        "reportercode",
        "partnercode",
        "Bloc_Modelling_4_rpt",
        "Bloc_Modelling_4_ptn",
        "ae_rpt",
        "ae_ptn",
        "em_rpt",
        "em_ptn",
        "lics_rpt",
        "lics_ptn",
        "asia_rpt",
        "asia_ptn",
        "ukr_2022_rpt",
        "ukr_2022_ptn",
    ]

    agg_dict = {col: "mean" for col in trade_cols}
    agg_dict.update({col: "first" for col in keep_first_cols if col in df_trade.columns})

    df_trade = (
        df_trade.groupby(["dyad", "ym"], as_index=False)
        .agg(agg_dict)
        .reset_index(drop=True)
    )

    # Recalculate year/month from ym to ensure alignment
    df_trade["year"] = df_trade["ym"].dt.year.astype(int)
    df_trade["month"] = df_trade["ym"].dt.month.astype(int)
    df_trade["post"] = (df_trade["ym"] >= POST_CUTOFF).astype(int)

    # linksCM3 logic
    df_trade["linksCM3"] = np.nan
    cond_within = (
        (df_trade["Bloc_Modelling_4_rpt"] == 1) & (df_trade["Bloc_Modelling_4_ptn"] == 1)
    ) | (
        (df_trade["Bloc_Modelling_4_rpt"] == 2) & (df_trade["Bloc_Modelling_4_ptn"] == 2)
    )
    cond_between = (
        (df_trade["Bloc_Modelling_4_rpt"] == 1) & (df_trade["Bloc_Modelling_4_ptn"] == 2)
    ) | (
        (df_trade["Bloc_Modelling_4_rpt"] == 2) & (df_trade["Bloc_Modelling_4_ptn"] == 1)
    )
    cond_unaligned = (
        (df_trade["Bloc_Modelling_4_ptn"] > 2) & df_trade["Bloc_Modelling_4_rpt"].notna()
    ) | (
        (df_trade["Bloc_Modelling_4_rpt"] > 2) & df_trade["Bloc_Modelling_4_ptn"].notna()
    )

    df_trade.loc[cond_within, "linksCM3"] = 1
    df_trade.loc[cond_between, "linksCM3"] = 2
    df_trade.loc[cond_unaligned, "linksCM3"] = 3

    # Interaction terms
    df_trade["btw"] = (df_trade["linksCM3"] == 2).astype(int)
    df_trade["una"] = (df_trade["linksCM3"] == 3).astype(int)
    df_trade["btwxpost"] = df_trade["btw"] * df_trade["post"]
    df_trade["unaxpost"] = df_trade["una"] * df_trade["post"]

    # Numeric identifiers for regression
    df_trade["sender_id"], _ = pd.factorize(df_trade["iso_rpt"])
    df_trade["receiver_id"], _ = pd.factorize(df_trade["iso_ptn"])

    df_trade["sender_ym"] = (
        df_trade["sender_id"].astype(str) + "_" + df_trade["ym"].astype(str)
    )
    df_trade["receiver_ym"] = (
        df_trade["receiver_id"].astype(str) + "_" + df_trade["ym"].astype(str)
    )
    
    print(f"✓ Prepared trade data: {len(df_trade)} observations")
    print(f"  Time span: {df_trade['ym'].min()} to {df_trade['ym'].max()}")
    print(f"  Unique dyads: {df_trade['dyad'].nunique()}")
    
    return df_trade


def run_ppml_regression(df, y_var, x_vars, fe_vars, cluster_vars=None):
    """
    Run PPML (Poisson Pseudo Maximum Likelihood) regression
    Uses Poisson regression with fixed effects
    """
    # For now, use a simplified approach with log transformation
    # Full PPML would require specialized packages like pyhdfe
    
    # Create log of dependent variable (with transformation to handle zeros)
    df_reg = df.copy()
    df_reg['log_' + y_var] = np.log(df_reg[y_var] + np.sqrt(1 + df_reg[y_var]**2))
    
    # Create lagged log
    df_reg = df_reg.sort_values(['dyad', 'date'])
    df_reg['log_total_trade_lag'] = df_reg.groupby('dyad')['log_total_trade'].shift(1)
    
    # Prepare regression data
    regression_vars = x_vars + ['log_total_trade_lag']
    df_reg = df_reg.dropna(subset=[y_var] + regression_vars + fe_vars)
    
    # Create dummy variables for fixed effects
    for fe_var in fe_vars:
        if fe_var not in regression_vars:
            dummies = pd.get_dummies(df_reg[fe_var], prefix=fe_var, drop_first=True)
            df_reg = pd.concat([df_reg, dummies], axis=1)
            regression_vars.extend(dummies.columns.tolist())
    
    # Prepare X and y
    X = df_reg[regression_vars].copy()
    y = df_reg[y_var].copy()
    
    # Add constant
    X = sm.add_constant(X)
    
    # Run Poisson regression (PPML approximation)
    try:
        model = Poisson(y, X).fit(cov_type='cluster', cov_kwds={'groups': df_reg[cluster_vars[0]]})
        return model, df_reg
    except Exception as e:
        print(f"  Error in PPML: {e}")
        # Fallback to OLS on log
        model = sm.OLS(df_reg['log_' + y_var], X).fit(cov_type='cluster', cov_kwds={'groups': df_reg[cluster_vars[0]]})
        return model, df_reg


def _build_fe_dummies(df, columns, drop_first=True):
    """Create dummy matrices for a list of fixed-effect columns."""
    matrices = []
    for col in columns:
        dummies = pd.get_dummies(df[col], prefix=col, drop_first=drop_first)
        matrices.append(dummies)
    return pd.concat(matrices, axis=1) if matrices else pd.DataFrame(index=df.index)


def run_regressions(df_trade):
    """
    Run PPML (levels) and OLS (log levels) regressions mimicking geo_frag_4.do:
      total_trade = β1 * (btwxpost) + β2 * (unaxpost) + FE(dyad, sender×time, receiver×time)
    """
    print("\n" + "=" * 80)
    print("Running Regressions (Directed Dyads)")
    print("=" * 80)

    regressions = []

    # Common FE design
    fe_columns = ["dyad", "sender_ym", "receiver_ym"]

    # ===================== PPML =====================
    print("\n[PPML] total_trade with dyad + sender×time + receiver×time FE")
    df_ppml = df_trade.dropna(subset=["total_trade", "btwxpost", "unaxpost", "dyad", "sender_ym", "receiver_ym"]).copy()
    if len(df_ppml) == 0:
        print("  ✗ No data available for PPML specification.")
    else:
        X_fe = _build_fe_dummies(df_ppml, fe_columns)
        X = pd.concat([df_ppml[["btwxpost", "unaxpost"]], X_fe], axis=1)
        y = df_ppml["total_trade"].astype(float)

        model = Poisson(y, sm.add_constant(X, has_constant="add"))
        try:
            res = model.fit(method="lbfgs", maxiter=1000, disp=0, cov_type="cluster", cov_kwds={"groups": df_ppml["dyad"]})
            print(f"  ✓ btwxpost: {res.params.get('btwxpost', np.nan):.4f}")
            print(f"  ✓ unaxpost: {res.params.get('unaxpost', np.nan):.4f}")

            regressions.append(
                {
                    "method": "PPML",
                    "btwxpost": res.params.get("btwxpost", np.nan),
                    "btwxpost_se": res.bse.get("btwxpost", np.nan),
                    "unaxpost": res.params.get("unaxpost", np.nan),
                    "unaxpost_se": res.bse.get("unaxpost", np.nan),
                    "nobs": int(res.nobs),
                }
            )
        except Exception as e:
            print(f"  ✗ PPML failed: {e}")

    # ===================== OLS (log) =====================
    print("\n[OLS] log(total_trade) with dyad + sender×time + receiver×time FE")
    df_ols = df_ppml[df_ppml["total_trade"] > 0].copy()
    if len(df_ols) == 0:
        print("  ✗ No positive trade observations for OLS specification.")
    else:
        df_ols["ln_total_trade"] = np.log(df_ols["total_trade"])
        X_fe = _build_fe_dummies(df_ols, fe_columns)
        X = pd.concat([df_ols[["btwxpost", "unaxpost"]], X_fe], axis=1)
        X = sm.add_constant(X, has_constant="add")
        y = df_ols["ln_total_trade"]

        try:
            res = sm.OLS(y, X).fit(cov_type="cluster", cov_kwds={"groups": df_ols["dyad"]})
            print(f"  ✓ btwxpost: {res.params.get('btwxpost', np.nan):.4f}")
            print(f"  ✓ unaxpost: {res.params.get('unaxpost', np.nan):.4f}")

            regressions.append(
                {
                    "method": "OLS (log)",
                    "btwxpost": res.params.get("btwxpost", np.nan),
                    "btwxpost_se": res.bse.get("btwxpost", np.nan),
                    "unaxpost": res.params.get("unaxpost", np.nan),
                    "unaxpost_se": res.bse.get("unaxpost", np.nan),
                    "nobs": int(res.nobs),
                }
            )
        except Exception as e:
            print(f"  ✗ OLS failed: {e}")

    return regressions


def create_output_table(results):
    """Create formatted regression output and save to bablab_python files"""
    if not results:
        print("\n⚠ No regression results to output.")
        return None

    df_results = pd.DataFrame(results)
    df_results = df_results[
        ["method", "btwxpost", "btwxpost_se", "unaxpost", "unaxpost_se", "nobs"]
    ]

    output_stem = DERIVED_DATA_DIR / "bablab_python"
    csv_path = output_stem.with_suffix(".csv")
    xlsx_path = output_stem.with_suffix(".xlsx")

    df_results.to_csv(csv_path, index=False)
    try:
        df_results.to_excel(xlsx_path, index=False)
    except Exception as e:
        print(f"⚠ Could not write Excel output ({e}); CSV saved instead.")

    print(f"\n✓ Saved regression results to {csv_path} (and {xlsx_path} if available).")
    print("\n" + "=" * 80)
    print("REGRESSION RESULTS")
    print("=" * 80)
    print(df_results.to_string(index=False))

    return df_results


def main():
    """Main execution function"""
    
    # Load bloc data
    try:
        df_blocs = load_bloc_data()
    except Exception as e:
        print(f"✗ Failed to load bloc data: {e}")
        return
    
    # Load trade data from bilateral_total_trade files (append multiple files)
    print("\n" + "-" * 80)
    print("Loading trade data...")
    
    # Find all bilateral trade files
    trade_files = sorted(list(SOURCE_DATA_DIR.glob("bilateral_total_trade*.csv")))
    if not trade_files:
        trade_files = sorted(list(SOURCE_DATA_DIR.glob("bilateral_total_trade*.xlsx")))
    
    if not trade_files:
        print("   ✗ Error: No bilateral_total_trade file found in data directory")
        print(f"   Expected file in: {SOURCE_DATA_DIR}")
        return
    
    print(f"   Found {len(trade_files)} trade data file(s):")
    for f in trade_files:
        print(f"     - {f.name}")
    
    try:
        # Load and append all files
        df_list = []
        for trade_file in trade_files:
            print(f"   Loading {trade_file.name}...")
            if trade_file.suffix == '.csv':
                df_temp = pd.read_csv(trade_file)
            else:
                df_temp = pd.read_excel(trade_file)
            
            print(f"     ✓ Loaded: {len(df_temp):,} observations")
            df_list.append(df_temp)
        
        # Concatenate all dataframes
        df_trade = pd.concat(df_list, ignore_index=True)
        print(f"   ✓ Combined all files: {len(df_trade):,} total observations")
        
        # Process and rename columns to match expected format
        # Original columns: reporterISO, partnerISO, period, total_trade_usd
        # Expected: iso_rpt, iso_ptn, year, month, total_trade
        
        # Rename columns
        if 'reporterISO' in df_trade.columns:
            df_trade = df_trade.rename(columns={'reporterISO': 'iso_rpt'})
        elif 'reporter_iso' in df_trade.columns:
            df_trade = df_trade.rename(columns={'reporter_iso': 'iso_rpt'})
        
        if 'partnerISO' in df_trade.columns:
            df_trade = df_trade.rename(columns={'partnerISO': 'iso_ptn'})
        elif 'partner_iso' in df_trade.columns:
            df_trade = df_trade.rename(columns={'partner_iso': 'iso_ptn'})
        
        # Handle total trade column
        if 'total_trade_usd' in df_trade.columns:
            df_trade['total_trade'] = df_trade['total_trade_usd']
        elif 'total_trade' not in df_trade.columns:
            # Try to calculate from imports/exports
            if 'imports_usd' in df_trade.columns and 'exports_usd' in df_trade.columns:
                df_trade['total_trade'] = df_trade['imports_usd'] + df_trade['exports_usd']
            else:
                raise ValueError("Cannot find total_trade column or imports/exports to calculate it")
        
        # Filter out world aggregate (partnerCode=0 or partnerISO=W00)
        initial_rows = len(df_trade)
        # Keep only rows where partner is NOT world aggregate
        mask = pd.Series(True, index=df_trade.index)
        if 'partnerCode' in df_trade.columns:
            mask = mask & (df_trade['partnerCode'] != 0)
        if 'partnerISO' in df_trade.columns:
            mask = mask & (df_trade['partnerISO'] != 'W00')
        
        df_trade = df_trade[mask].copy()
        print(f"   ✓ Filtered out world aggregates: {len(df_trade):,} observations ({initial_rows - len(df_trade):,} removed)")
        
        # Process period column (format: YYYYMM, e.g., 202401 = 2024 January, 202502 = 2025 February)
        if 'period' in df_trade.columns:
            # Convert period (YYYYMM format: year and month combined) to separate year and month
            df_trade['period_str'] = df_trade['period'].astype(str).str.zfill(6)  # Ensure 6 digits
            df_trade['year'] = df_trade['period_str'].str[:4].astype(int)
            df_trade['month'] = df_trade['period_str'].str[4:6].astype(int)
            
            # Validate month range
            invalid_months = (df_trade['month'] < 1) | (df_trade['month'] > 12)
            if invalid_months.any():
                print(f"   ⚠ Warning: Found {invalid_months.sum()} rows with invalid month values")
                df_trade = df_trade[~invalid_months].copy()
            
            # Format dates for display (convert to int first to avoid float formatting issues)
            min_year = int(df_trade['year'].min())
            min_month = int(df_trade['month'].min())
            max_year = int(df_trade['year'].max())
            max_month = int(df_trade['month'].max())
            print(f"   ✓ Parsed period column (YYYYMM): date range {min_year}-{min_month:02d} to {max_year}-{max_month:02d}")
        elif 'year' not in df_trade.columns or 'month' not in df_trade.columns:
            raise ValueError("Need 'period' column (YYYYMM format) or 'year' and 'month' columns")
        
        # Ensure required columns exist
        required_cols = ['iso_rpt', 'iso_ptn', 'year', 'month', 'total_trade']
        missing_cols = [col for col in required_cols if col not in df_trade.columns]
        if missing_cols:
            raise ValueError(f"Missing required columns: {missing_cols}")
        
        # Remove rows with missing critical data
        before_drop = len(df_trade)
        df_trade = df_trade.dropna(subset=['iso_rpt', 'iso_ptn', 'total_trade'])
        print(f"   ✓ Removed rows with missing data: {len(df_trade):,} observations ({before_drop - len(df_trade):,} removed)")
        
        print(f"   ✓ Final trade dataset: {len(df_trade):,} observations")
        print(f"     Unique country pairs: {df_trade[['iso_rpt', 'iso_ptn']].drop_duplicates().shape[0]}")
        
    except Exception as e:
        print(f"   ✗ Error loading/processing trade data: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # Filter to countries that exist in bloc data (reduces dataset size significantly)
    print("\n   Filtering to countries in bloc data...")
    valid_countries = set(df_blocs['iso_rpt'].dropna().unique())
    initial_count = len(df_trade)
    df_trade = df_trade[
        df_trade['iso_rpt'].isin(valid_countries) & 
        df_trade['iso_ptn'].isin(valid_countries)
    ].copy()
    print(f"   ✓ Filtered to countries in bloc data: {len(df_trade):,} observations ({initial_count - len(df_trade):,} removed)")
    
    # Create bloc linkages
    try:
        print("\n" + "=" * 80)
        print("STEP: Creating bloc linkages...")
        print(f"Starting with {len(df_trade):,} rows, {df_trade.memory_usage(deep=True).sum() / 1024**2:.1f} MB")
        df_trade = create_bloc_linkages(df_trade, df_blocs)
        print(f"After bloc linkages: {len(df_trade):,} rows, {df_trade.memory_usage(deep=True).sum() / 1024**2:.1f} MB")
        print("✓ Bloc linkages created successfully")
    except Exception as e:
        print(f"✗ Failed to create bloc linkages: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # Prepare trade data
    try:
        print("\n" + "=" * 80)
        print("STEP: Preparing trade data...")
        df_trade = prepare_trade_data(df_trade)
        print("✓ Trade data prepared successfully")
    except Exception as e:
        print(f"✗ Failed to prepare trade data: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # Run regressions
    results = run_regressions(df_trade)
    
    # Create output table
    if results:
        create_output_table(results)
    
    # Save processed data
    output_data_file = DERIVED_DATA_DIR / "processed_trade_data_with_blocs.csv"
    df_trade.to_csv(output_data_file, index=False)
    print(f"\n✓ Saved processed data to: {output_data_file}")
    
    print("\n" + "=" * 80)
    print("Analysis Complete!")
    print("=" * 80)


if __name__ == "__main__":
    main()

