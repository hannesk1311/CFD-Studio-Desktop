/*---------------------------------------------------------------------------*\
    Felder des Kondensationsmodells im Gasgebiet (einmal angelegt, egal ob
    zuerst die fvOption oder das Function Object konstruiert wird):

        cfdsQ     W/m2   Wandquelle Gasseite (latent + Saugterm + Strahlung)
        cfdsQNbr  W/m2   dieselbe Quelle für die Festkörperseite
        cfdsMdot  kg/m2/s Kondensatstrom je Wandfläche (relaxiert)
        cfdsSh    W/m3   Zellquelle der Enthalpie
\*---------------------------------------------------------------------------*/

#ifndef cfdsCondensationFields_H
#define cfdsCondensationFields_H

#include "volFields.H"

namespace Foam
{
namespace cfds
{

volScalarField& conditionField
(
    const fvMesh& mesh,
    const word& name,
    const dimensionSet& dims
);

void createFields(const fvMesh& mesh);

} // End namespace cfds
} // End namespace Foam

#endif
