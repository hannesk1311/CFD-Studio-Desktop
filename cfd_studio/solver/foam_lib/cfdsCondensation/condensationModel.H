/*---------------------------------------------------------------------------*\
    Gasseitige Wandkondensation - reine Formeln ohne Feldzugriff.

    Stoffübergang aus dem Wärmeübergang (Lewis-Analogie):
        g   = alphaEff * delta * Le^(-2/3)                      kg/(m2 s)
        m*  = g * max(0, ln((1 - Yw)/(1 - Y)))                  kg/(m2 s)
    Yw: Sättigungs-Massenanteil bei der Wandtemperatur, Y: Wandzelle.
    Sättigungsdruck (Antoine) und Verdampfungswärme wie im CFD-Studio-Löser
    (cfd_studio/solver/cht_energy.py).
\*---------------------------------------------------------------------------*/

#ifndef cfdsCondensationModel_H
#define cfdsCondensationModel_H

#include <algorithm>
#include <cmath>

namespace cfds
{

const double M_H2O = 18.015;        // g/mol
const double Y_MAX = 0.999;
const double X_MAX = 0.999;

inline double clip(const double v, const double lo, const double hi)
{
    return std::min(std::max(v, lo), hi);
}

//- Sättigungsdampfdruck in Pa; T in K
inline double saturationPressure(const double T)
{
    const double t = clip(T - 273.15, -30.0, 150.0);
    return 133.322*std::pow(10.0, 8.07131 - 1730.63/(233.426 + t));
}

//- Sättigungs-Massenanteil an der Wand; p absolut in Pa, mDry in g/mol
inline double saturationMassFraction
(
    const double T,
    const double p,
    const double mDry
)
{
    const double x = std::min(saturationPressure(T)/std::max(p, 1.0), X_MAX);
    return x*M_H2O/(x*M_H2O + (1.0 - x)*mDry);
}

//- dYw/dT in 1/K (Differenzenquotient)
inline double saturationSlope
(
    const double T,
    const double p,
    const double mDry
)
{
    const double h = 0.01;
    return
    (
        saturationMassFraction(T + h, p, mDry)
      - saturationMassFraction(T - h, p, mDry)
    )/(2*h);
}

//- Verdampfungswärme in J/kg; T in K
inline double latentHeat(const double T)
{
    return (2501.0 - 2.37*(T - 273.15))*1000.0;
}

//- Treibende Größe ln((1 - Yw)/(1 - Y)), nie negativ
inline double drivingForce(const double Yw, const double Y)
{
    const double yw = clip(Yw, 0.0, Y_MAX);
    const double y = clip(Y, 0.0, Y_MAX);
    return std::max(0.0, std::log((1.0 - yw)/(1.0 - y)));
}

//- Senke S = G*L(Y)*(1 - Y) und ihre implizite Linearisierung
//  S(Y) ~ S + Sp*(Y - Ystar) mit Sp = max(0, G*(1 - L)); G = g*A
inline void sinkTerms
(
    const double G,
    const double Yw,
    const double Ystar,
    double& S,
    double& Sp
)
{
    const double L = drivingForce(Yw, Ystar);
    if (L <= 0)
    {
        S = 0;
        Sp = 0;
        return;
    }
    S = G*L*(1.0 - clip(Ystar, 0.0, Y_MAX));
    Sp = std::max(0.0, G*(1.0 - L));
}

//- Unterrelaxation: lambda = clamp(1/(1 + hLat/(2K)), 0.01, lambdaMax)
//  hLat = g*r*dYw/dT, K = kappaEff*delta, beides W/(m2 K)
inline double relaxationFactor
(
    const double hLat,
    const double K,
    const double lambdaMax
)
{
    const double l = 1.0/(1.0 + std::max(hLat, 0.0)/(2.0*std::max(K, 1e-30)));
    return clip(l, 0.01, std::max(lambdaMax, 0.01));
}

//- Wandquelle für die Festkörperseite, wenn zwischen Gas und Festkörper der
//  Schichtwiderstand R liegt (turbulentTemperatureRadCoupledMixed)
inline double solidSideFlux(const double q, const double K, const double R)
{
    return q/(1.0 + K*std::max(R, 0.0));
}

//- Anteil der Zielkondensation: 0 bis Iteration n0, linear bis n0 + ramp auf 1
inline double rampFactor(const double t, const double n0, const double ramp)
{
    if (t < n0) return 0;
    if (ramp <= 0) return 1;
    return clip((t - n0)/ramp, 0.0, 1.0);
}

} // End namespace cfds

#endif
