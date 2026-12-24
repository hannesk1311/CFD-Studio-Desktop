#include "cfdsCondensationFields.H"

Foam::volScalarField& Foam::cfds::conditionField
(
    const fvMesh& mesh,
    const word& name,
    const dimensionSet& dims
)
{
    if (!mesh.foundObject<volScalarField>(name))
    {
        // READ_IF_PRESENT: beim Fortsetzen kommen die Werte aus dem Zeitordner
        regIOobject::store
        (
            new volScalarField
            (
                IOobject
                (
                    name,
                    mesh.time().timeName(),
                    mesh,
                    IOobject::READ_IF_PRESENT,
                    IOobject::AUTO_WRITE
                ),
                mesh,
                dimensionedScalar(dims, Zero)
            )
        );
    }
    return mesh.lookupObjectRef<volScalarField>(name);
}


void Foam::cfds::createFields(const fvMesh& mesh)
{
    conditionField(mesh, "cfdsQ", dimPower/dimArea);
    conditionField(mesh, "cfdsQNbr", dimPower/dimArea);
    conditionField(mesh, "cfdsMdot", dimMass/dimArea/dimTime);
    conditionField(mesh, "cfdsSh", dimPower/dimVolume);
}
