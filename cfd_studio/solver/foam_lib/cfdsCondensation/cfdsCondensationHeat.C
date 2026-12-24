#include "cfdsCondensationHeat.H"
#include "cfdsCondensationFields.H"
#include "fvMatrices.H"
#include "addToRunTimeSelectionTable.H"

namespace Foam
{
namespace fv
{
    defineTypeNameAndDebug(cfdsCondensationHeat, 0);
    addToRunTimeSelectionTable(option, cfdsCondensationHeat, dictionary);
}
}


Foam::fv::cfdsCondensationHeat::cfdsCondensationHeat
(
    const word& name,
    const word& modelType,
    const dictionary& dict,
    const fvMesh& mesh
)
:
    fv::option(name, modelType, dict, mesh)
{
    fieldNames_ = coeffs_.getOrDefault<wordList>("fields", wordList(1, "h"));
    fv::option::resetApplied();
    cfds::createFields(mesh);
}


void Foam::fv::cfdsCondensationHeat::addSup
(
    const volScalarField& rho,
    fvMatrix<scalar>& eqn,
    const label fieldi
)
{
    eqn += mesh_.lookupObject<volScalarField>("cfdsSh");
}
