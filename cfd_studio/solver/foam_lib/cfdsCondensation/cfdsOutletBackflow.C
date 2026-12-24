#include "cfdsOutletBackflow.H"
#include "addToRunTimeSelectionTable.H"
#include "volFields.H"
#include "surfaceFields.H"
#include "mixedFvPatchFields.H"

namespace Foam
{
namespace functionObjects
{
    defineTypeNameAndDebug(cfdsOutletBackflow, 0);
    addToRunTimeSelectionTable
    (
        functionObject,
        cfdsOutletBackflow,
        dictionary
    );
}
}


Foam::functionObjects::cfdsOutletBackflow::cfdsOutletBackflow
(
    const word& name,
    const Time& runTime,
    const dictionary& dict
)
:
    fvMeshFunctionObject(name, runTime, dict)
{
    read(dict);
}


bool Foam::functionObjects::cfdsOutletBackflow::read(const dictionary& dict)
{
    fvMeshFunctionObject::read(dict);
    dict.readEntry("patches", patchNames_);
    dict.readEntry("fields", fieldNames_);
    for (const word& patch : patchNames_)
    {
        if (mesh_.boundaryMesh().findPatchID(patch) < 0)
        {
            FatalIOErrorInFunction(dict)
                << "Patch " << patch << " fehlt im Gebiet " << mesh_.name()
                << exit(FatalIOError);
        }
    }
    return true;
}


bool Foam::functionObjects::cfdsOutletBackflow::execute()
{
    const auto& phi = mesh_.lookupObject<surfaceScalarField>("phi");

    for (const word& patchName : patchNames_)
    {
        const label patchi = mesh_.boundaryMesh().findPatchID(patchName);
        const scalarField out(max(phi.boundaryField()[patchi], scalar(0)));
        const scalar flow = gSum(out);
        if (flow <= SMALL)
        {
            continue;
        }
        for (const word& fieldName : fieldNames_)
        {
            auto* fld = mesh_.getObjectPtr<volScalarField>(fieldName);
            if (!fld)
            {
                continue;
            }
            auto& pf = fld->boundaryFieldRef()[patchi];
            if (!isA<mixedFvPatchScalarField>(pf))
            {
                continue;
            }
            const scalar value = gSum(out*pf.patchInternalField()())/flow;
            refCast<mixedFvPatchScalarField>(pf).refValue() = value;
        }
    }
    return true;
}


bool Foam::functionObjects::cfdsOutletBackflow::write()
{
    return true;
}
