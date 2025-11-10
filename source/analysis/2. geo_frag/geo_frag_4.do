////////////////////////////////////////////////////////////////////////////////
// Monthly Trade & Bloc Analysis (MONTHLY, directed dyads; within=baseline)
//
// Inputs (edit paths if needed):
//   - $proj/source/data/2.geo_frag/blocs.dta
//   - $proj/source/data/2.geo_frag/bilateral_total_trade_2024m1_2024m12.csv
//   - $proj/source/data/2.geo_frag/bilateral_total_trade_2025m1_2025m7.csv
//
// Outputs:
//   - $proj/derived/data/2.geo_frag/monthly_bilateral_from_monthly.dta
//   - $proj/source/data/2.geo_frag/overall_tradepartner_change_blocs_monthly.dta
//   - $proj/derived/data/2.geo_frag/results_trade_frag.xlsx
////////////////////////////////////////////////////////////////////////////////

clear all
set more off
version 18.0

////////////////////////////////////////////////////////////////////////////////
// 0) Paths & setup
////////////////////////////////////////////////////////////////////////////////
global proj   "/Users/yafan/Desktop/Thesis/trade_diversion"

global input  "$proj/source/data/2.geo_frag"
global raw    "$proj/source/data/2.geo_frag"
global tables "$proj/derived/data/2.geo_frag"

cap mkdir "$proj/derived"
cap mkdir "$proj/derived/data"
cap mkdir "$proj/derived/data/2.geo_frag"

local blocs_dta    "$input/blocs.dta"
local csv_2024     "$raw/bilateral_total_trade_2024m1_2024m12.csv"
local csv_2025     "$raw/bilateral_total_trade_2025m1_2025m7.csv"
local monthly_dta  "$proj/derived/data/2.geo_frag/monthly_bilateral_from_monthly.dta"
local merged_dta   "$proj/source/data/2.geo_frag/overall_tradepartner_change_blocs_monthly.dta"

// Post cutoff (EDIT THIS ONE LINE if you want a different post month)
local POST_CUTOFF "2025m1"
cap which ppmlhdfe
if _rc ssc install ppmlhdfe, replace
cap which reghdfe
if _rc ssc install reghdfe, replace
cap which ftools
if _rc ssc install ftools, replace
cap which outreg2
if _rc ssc install outreg2, replace

////////////////////////////////////////////////////////////////////////////////
// 1) Importer: CSV -> monthly panel (no collapse)
////////////////////////////////////////////////////////////////////////////////
program drop _all
program define _imp_one_csv, rclass
    syntax using/, saveas(string)

    import delimited "`using'", varnames(1) case(lower) stringcols(_all) clear

    // normalize ISO IDs -> iso_rpt / iso_ptn
    capture confirm variable iso_rpt
    if _rc {
        capture confirm variable reporteriso
        if !_rc rename reporteriso iso_rpt
        else {
            capture confirm variable reporter
            if !_rc rename reporter iso_rpt
            else {
                capture confirm variable iso3_rpt
                if !_rc rename iso3_rpt iso_rpt
            }
        }
    }
    capture confirm variable iso_ptn
    if _rc {
        capture confirm variable partneriso
        if !_rc rename partneriso iso_ptn
        else {
            capture confirm variable partner
            if !_rc rename partner iso_ptn
            else {
                capture confirm variable iso3_ptn
                if !_rc rename iso3_ptn iso_ptn
            }
        }
    }

    // year / month (parse if needed)
    capture confirm variable year
    local has_y = !_rc
    capture confirm variable month
    local has_m = !_rc
    if (!`has_y' | !`has_m') {
        local periodvar ""
        foreach cand in period time date ym yyyymm {
            capture confirm variable `cand'
            if !_rc local periodvar "`cand'"
            if "`periodvar'"!="" continue, break
        }
        if "`periodvar'"!="" {
            gen str20 __p = lower(trim(`periodvar'))
            gen int year  = .
            gen int month = .
            replace year  = real(substr(__p,1,4)) if regexm(__p,"^[0-9]{4}")
            replace month = real(subinstr(substr(__p,6,.),"m","",.)) if regexm(__p,"^[0-9]{4}m[0-9]{1,2}$")
            replace month = real(substr(__p,5,2)) if missing(month) & regexm(__p,"^[0-9]{6}$")
            replace month = real(substr(__p,6,2)) if missing(month) & regexm(__p,"^[0-9]{4}[-/][0-9]{2}$")
            drop __p
        }
        else {
            di as err "Cannot find year/month or a parsable period column in `using'"
            error 498
        }
    }
    destring year month, replace ignore("mM-/_ ")

    // total_trade (prefer total_trade_usd; else imports_usd+exports_usd)
    capture confirm variable total_trade
    if _rc {
        capture confirm variable total_trade_usd
        if !_rc rename total_trade_usd total_trade
        else {
            capture confirm variable imports_usd
            capture confirm variable exports_usd
            if _rc==0 & c(rc)==0 {
                capture confirm numeric variable imports_usd
                if _rc destring imports_usd, replace ignore(", ")
                capture confirm numeric variable exports_usd
                if _rc destring exports_usd, replace ignore(", ")
                gen double total_trade = imports_usd + exports_usd
            }
            else {
                di as err "Need total_trade, total_trade_usd, or imports_usd+exports_usd."
                error 498
            }
        }
    }

    // monthly index
    gen int ym = ym(year, month)
    format ym %tm

    // keep ids + codes + trade vars
    local keepers "iso_rpt iso_ptn year month ym reportercode partnercode"
    foreach pat in total_trade trade_* imports_* exports_* {
        capture unab tmp : `pat'
        if !_rc local keepers `keepers' `tmp'
    }
    keep `keepers'

    save "`saveas'", replace
end

tempfile m24 m25
_imp_one_csv using "`csv_2024'", saveas("`m24'")
_imp_one_csv using "`csv_2025'", saveas("`m25'")

use "`m24'", clear
append using "`m25'"
order iso_rpt iso_ptn year month ym
sort iso_rpt iso_ptn ym
save "`monthly_dta'", replace

////////////////////////////////////////////////////////////////////////////////
// 2) blocs.dta -> minimal tmp for merges (on iso_rpt)
////////////////////////////////////////////////////////////////////////////////
use "`blocs_dta'", clear

// create em from emde if needed
capture confirm variable em
if _rc {
    capture confirm variable emde
    if !_rc gen byte em = emde
}

// keep necessary vars; blocs.dta uses iso_rpt
keep iso_rpt ae em lics asia ukr_2022 Bloc_Modelling_4
duplicates drop
sort iso_rpt
tempfile blocs_tmp
save "`blocs_tmp'", replace

////////////////////////////////////////////////////////////////////////////////
// 3) Merge blocs onto monthly trade (both sides)
////////////////////////////////////////////////////////////////////////////////
use "`monthly_dta'", clear

// reporter side
merge m:1 iso_rpt using "`blocs_tmp'"
drop if _m==2
drop _m
foreach v in ae em lics asia ukr_2022 Bloc_Modelling_4 {
    rename `v' `v'_rpt
}

// partner side via renamed key
preserve
use "`blocs_tmp'", clear
rename iso_rpt iso_ptn
tempfile blocs_ptn
save "`blocs_ptn'", replace
restore

merge m:1 iso_ptn using "`blocs_ptn'"
drop if _m==2
drop _m
foreach v in ae em lics asia ukr_2022 Bloc_Modelling_4 {
    rename `v' `v'_ptn
}

// fill specific ukr_2022 gaps (as per your earlier logic)
replace ukr_2022_rpt = 1 if inlist(iso_rpt,"ABW","KOS")
replace ukr_2022_rpt = 2 if inlist(iso_rpt,"HKG","MAC")
replace ukr_2022_ptn = 1 if inlist(iso_ptn,"ABW","KOS","PRI")
replace ukr_2022_ptn = 2 if inlist(iso_ptn,"HKG","MAC","WBG")

save "`merged_dta'", replace

////////////////////////////////////////////////////////////////////////////////
// 4) Time & dyad, de-dup average, compute bloc links
////////////////////////////////////////////////////////////////////////////////
use "`merged_dta'", clear

// ensure ym; then define post (per your latest instruction: after 2025m1)
capture confirm variable ym
if _rc {
    gen int ym = ym(year, month)
    format ym %tm
}
capture drop post
gen byte post = (ym >= tm(`POST_CUTOFF'))
label var post "Post-period (>= `POST_CUTOFF')"

// numeric directed dyad from codes (order matters)
capture confirm numeric variable reportercode
if _rc destring reportercode, replace ignore(", ")
capture confirm numeric variable partnercode
if _rc destring partnercode, replace ignore(", ")
capture drop dyad
egen long dyad = group(iso_rpt iso_ptn)
label var dyad "Directed dyad (iso_rpt -> iso_ptn)"

// average duplicates within (dyad, ym)
preserve
    // gather trade vars to mean
    local toavg
    foreach pat in total_trade trade_* imports_* exports_* {
        capture unab _tmp : `pat'
        if !_rc local toavg `toavg' `_tmp'
    }
    // coerce strings to numeric if needed
    if "`toavg'" != "" {
        capture noisily ds `toavg', has(type string)
        local tofix `r(varlist)'
        if "`tofix'" != "" {
            quietly foreach v of local tofix {
                cap destring `v', replace ignore(" ,.$€£%")
            }
        }
        capture noisily ds `toavg', has(type numeric)
        local toavg_num `r(varlist)'
    }
    // keep keys + numeric trade + bloc ids + iso for mapping
    keep dyad ym year month `toavg_num' Bloc_Modelling_4_rpt Bloc_Modelling_4_ptn iso_rpt iso_ptn
    if "`toavg_num'" == "" {
        gen double total_trade = .
        local toavg_num total_trade
    }
    collapse (mean) `toavg_num' (firstnm) year month Bloc_Modelling_4_rpt Bloc_Modelling_4_ptn iso_rpt iso_ptn, by(dyad ym)
    tempfile _avg
    save "`_avg'", replace
restore
use "`_avg'", clear

// CM3 links (3-bloc from commodities logic)
capture drop linksCM3
gen byte linksCM3 = .
replace linksCM3 = 1 if Bloc_Modelling_4_ptn==1 & Bloc_Modelling_4_rpt==1
replace linksCM3 = 1 if Bloc_Modelling_4_ptn==2 & Bloc_Modelling_4_rpt==2
replace linksCM3 = 2 if Bloc_Modelling_4_ptn==1 & Bloc_Modelling_4_rpt==2
replace linksCM3 = 2 if Bloc_Modelling_4_ptn==2 & Bloc_Modelling_4_rpt==1
replace linksCM3 = 3 if Bloc_Modelling_4_ptn>2 & Bloc_Modelling_4_rpt!=.
replace linksCM3 = 3 if Bloc_Modelling_4_rpt>2 & Bloc_Modelling_4_ptn!=.

// Label categories and set Within as baseline via ib1. later
label define LCM3 1 "Within" 2 "Between" 3 "Unaligned"
label values linksCM3 LCM3

// panel set AFTER de-dup
tsset dyad ym

////////////////////////////////////////////////////////////////////////////////
// 5) Regressions: Trade Fragmentation
//    Y_sdt = β_1(BetweenBloc_sd × Post_t) + β_2(Nonaligned_sd × Post_t) 
//           + δ_sd + τ_st + φ_dt + ε_sdt
//    Where:
//      - Y_sdt: Log trade (levels) - standard in trade fragmentation papers
//      - δ_sd: Country-pair fixed effect
//      - τ_st: Sender-time (exporter-time) fixed effect  
//      - φ_dt: Partner-time (importer-time) fixed effect
//    Note: With country-time FEs, this captures changes relative to baseline
//    Outputs:  $tables/results_trade_frag.xls
////////////////////////////////////////////////////////////////////////////////

cap mkdir "$tables"

* Ensure monthly panel setup
capture confirm variable ym
if _rc {
    gen int ym = ym(year, month)
    format ym %tm
}
capture drop post
gen byte post = (ym >= tm(`POST_CUTOFF'))
label var post "Post-period (>= `POST_CUTOFF')"

* Sort by dyad and time for lags
tsset dyad ym

* ====================== Prepare trade variables ======================
* Note: PPML can handle zeros, but OLS log needs positive values
* We'll prepare both but do PPML first before dropping zeros

* ====================== Create interaction terms ======================
* linksCM3: 1=Within, 2=Between, 3=Unaligned
capture drop btw una btwxpost unaxpost
gen byte btw = (linksCM3==2)
gen byte una = (linksCM3==3)
gen byte btwxpost = btw * post
gen byte unaxpost = una * post

label var btw "Between-bloc dyad"
label var una "Unaligned dyad"
label var btwxpost "Between × Post"
label var unaxpost "Unaligned × Post"

* ====================== Create sender and receiver identifiers ======================
* For directed dyads, we need to identify sender and receiver
* Use iso_rpt as sender (exporter) and iso_ptn as receiver (importer)
capture confirm variable iso_rpt
if _rc {
    di as err "Need iso_rpt and iso_ptn to create sender/receiver FEs"
    error 498
}

* Create numeric identifiers for countries (needed for reghdfe)
* Encode sender (exporter) and receiver (importer) as numeric
capture drop sender_id receiver_id
encode iso_rpt, gen(sender_id)
encode iso_ptn, gen(receiver_id)

* Create sender-time and receiver-time FE identifiers
* For reghdfe, we need to create interaction terms
* Sender-time: sender_id × ym (exporter-time FE)
* Receiver-time: receiver_id × ym (importer-time FE)
* reghdfe will handle this automatically with absorb(sender_id#ym receiver_id#ym)

* ==============================================================================
* PPML Regression: Trade in Levels
* Y_sdt = β_1(BetweenBloc_sd × Post_t) + β_2(Nonaligned_sd × Post_t) 
*        + δ_sd + τ_st + φ_dt + ε_sdt
* 
* Where Y_sdt = total_trade (levels) for PPML
* With country-time FEs, coefficients show deviation from baseline trends
* ==============================================================================

* PPML with dyad FE, sender-time FE, receiver-time FE
* δ_sd (country-pair FE) = dyad
* τ_st (sender-time FE) = sender_id#ym  
* φ_dt (receiver-time FE) = receiver_id#ym
* Note: PPML can handle zeros in trade, so we don't drop them here
ppmlhdfe total_trade btwxpost unaxpost, ///
    absorb(dyad sender_id#ym receiver_id#ym) vce(cluster dyad)

outreg2 using "$tables/results_trade_frag.xls", excel replace nocons se label ///
    bdec(4) tdec(3) ///
    keep(btwxpost unaxpost) ///
    addtext(Dyad FE, Y, Sender-Time FE, Y, Receiver-Time FE, Y, Dep Var, Trade, Method, PPML)

* ==============================================================================
* OLS Regression: Log Trade (Levels)
* Y_sdt = β_1(BetweenBloc_sd × Post_t) + β_2(Nonaligned_sd × Post_t) 
*        + δ_sd + τ_st + φ_dt + ε_sdt
* 
* Where Y_sdt = log(trade_sdt) in levels
* With country-time FEs, coefficients show deviation from baseline trends
* ==============================================================================

* Drop missing values for log
drop if missing(total_trade) | total_trade <= 0
capture drop ln_total_trade
gen double ln_total_trade = ln(total_trade)
label var ln_total_trade "Log total trade (USD) - Y_sdt"

* Drop missing values
drop if missing(ln_total_trade)

* Regression with dyad FE, sender-time FE, receiver-time FE
* δ_sd (country-pair FE) = dyad
* τ_st (sender-time FE) = sender_id#ym  
* φ_dt (receiver-time FE) = receiver_id#ym
reghdfe ln_total_trade btwxpost unaxpost, ///
    absorb(dyad sender_id#ym receiver_id#ym) vce(cluster dyad)

outreg2 using "$tables/results_trade_frag.xls", excel append nocons se label ///
    bdec(4) tdec(3) ///
    keep(btwxpost unaxpost) ///
    addtext(Dyad FE, Y, Sender-Time FE, Y, Receiver-Time FE, Y, Dep Var, Log Trade, Method, OLS)


di as res "=== Done. Files written to: $tables (Trade Fragmentation Results) ==="

