/*---------------------------------------------------------------------------*\
    Function Object: Wandkondensation in einem Gasgebiet von
    chtMultiRegionSimpleFoam (stationär). Kein Zweiphasenlöser.

    Je Iteration (nach dem Löserschritt):
      1. Energierest des gerade gerechneten Zustands,
      2. H2O-Transportgleichung auf dem Massenfluss phi des Lösers
         (Senke als implizit linearisierte Zellsenke, Wand zeroGradient),
      3. neuer Kondensatstrom (unterrelaxiert), daraus
         - U an der Wand: Absaugung m''/rho (Massensenke der Druckgleichung),
         - cfdsQ / cfdsQNbr: Verdampfungswärme und Saugterm an der Wand,
         - cfdsSh: Enthalpiequelle der Wandzelle,
      4. Bilanzzeile in postProcessing/<region>/<name>/<Start>/balance.dat.

    Nicht abgebildet: Filmdicke und Filmwiderstand, Abtropfen, Ablauf,
    Wiederverdampfung, Nebel im Gasraum, Eis.

        cfds_abgas
        {
            type            cfdsWallCondensation;
            libs            ("/pfad/libcfdsCondensation.so");
            region          abgas;
            patches         (abgas_to_rohr);
            yIn             0.1;
            MDry            28.9;       // g/mol, trockenes Gas
            startIteration  500;
            rampIterations  200;
            Le              0.85;
            Sc              0.6;
            Sct             0.85;
            relaxMax        0.2;
            radiation       false;      // qr des Strahlungsmodells mitführen
            layerResistance { abgas_to_rohr 0.001; }    // m2 K/W
        }
\*---------------------------------------------------------------------------*/

#ifndef cfdsWallCondensation_H
#define cfdsWallCondensation_H

#include "fvMeshFunctionObject.H"
#include "volFields.H"
#include "scalarList.H"
#include <fstream>

namespace Foam
{
namespace functionObjects
{

class cfdsWallCondensation
:
    public fvMeshFunctionObject
{
    // Private Data

        wordList patchNames_;
        labelList patchIDs_;
        scalarList resistance_;
        scalar yIn_;
        scalar MDry_;
        scalar start_;
        scalar ramp_;
        scalar Le_;
        scalar Sc_;
        scalar Sct_;
        scalar relaxMax_;
        bool radiation_;
        autoPtr<std::ofstream> file_;

    // Private Member Functions

        void openFile();

public:

    TypeName("cfdsWallCondensation");

    cfdsWallCondensation
    (
        const word& name,
        const Time& runTime,
        const dictionary& dict
    );

    virtual ~cfdsWallCondensation() = default;

    virtual bool read(const dictionary& dict);

    virtual bool execute();

    virtual bool write();
};

} // End namespace functionObjects
} // End namespace Foam

#endif
