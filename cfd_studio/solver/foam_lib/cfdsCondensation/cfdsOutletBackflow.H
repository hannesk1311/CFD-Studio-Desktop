/*---------------------------------------------------------------------------*\
    Function Object: Rückströmung an Austritten.

    inletOutlet gibt zurückströmendem Fluid den festen inletValue - in CFD Studio
    die Eintrittstemperatur. Hier wird er je Iteration auf den massenstrom-
    gewichteten Wert des gerade ausströmenden Fluids gesetzt.

        cfdsBackflow_wasser
        {
            type    cfdsOutletBackflow;
            libs    ("/pfad/libcfdsCondensation.so");
            region  wasser;
            patches (fluid1__aus);
            fields  (T);
        }
\*---------------------------------------------------------------------------*/

#ifndef cfdsOutletBackflow_H
#define cfdsOutletBackflow_H

#include "fvMeshFunctionObject.H"

namespace Foam
{
namespace functionObjects
{

class cfdsOutletBackflow
:
    public fvMeshFunctionObject
{
    wordList patchNames_;
    wordList fieldNames_;

public:

    TypeName("cfdsOutletBackflow");

    cfdsOutletBackflow
    (
        const word& name,
        const Time& runTime,
        const dictionary& dict
    );

    virtual ~cfdsOutletBackflow() = default;

    virtual bool read(const dictionary& dict);

    virtual bool execute();

    virtual bool write();
};

} // End namespace functionObjects
} // End namespace Foam

#endif
