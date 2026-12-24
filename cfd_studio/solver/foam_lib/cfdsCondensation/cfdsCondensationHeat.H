/*---------------------------------------------------------------------------*\
    fvOption: addiert das Feld cfdsSh (W/m3) zur Enthalpiegleichung.

    Es entsteht in chtMultiRegionSimpleFoam vor dem ersten Rechenschritt und
    legt deshalb auch die Felder an, die die gekoppelte Temperaturrandbedingung
    (qr cfdsQ) braucht.

        condHeat
        {
            type    cfdsCondensationHeat;
            fields  (h);
        }
\*---------------------------------------------------------------------------*/

#ifndef cfdsCondensationHeat_H
#define cfdsCondensationHeat_H

#include "fvOption.H"

namespace Foam
{
namespace fv
{

class cfdsCondensationHeat
:
    public fv::option
{
public:

    TypeName("cfdsCondensationHeat");

    cfdsCondensationHeat
    (
        const word& name,
        const word& modelType,
        const dictionary& dict,
        const fvMesh& mesh
    );

    virtual ~cfdsCondensationHeat() = default;

    using fv::option::addSup;

    virtual void addSup
    (
        const volScalarField& rho,
        fvMatrix<scalar>& eqn,
        const label fieldi
    );
};

} // End namespace fv
} // End namespace Foam

#endif
