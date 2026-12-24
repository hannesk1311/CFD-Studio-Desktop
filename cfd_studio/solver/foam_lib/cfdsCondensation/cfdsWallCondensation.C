#include "cfdsWallCondensation.H"
#include "cfdsCondensationFields.H"
#include "condensationModel.H"
#include "addToRunTimeSelectionTable.H"
#include "fvm.H"
#include "fvc.H"
#include "fvMatrices.H"
#include "surfaceFields.H"
#include "wallPolyPatch.H"
#include "fluidThermo.H"
#include "turbulentFluidThermoModel.H"
#include "temperatureCoupledBase.H"
#include "OSspecific.H"

namespace Foam
{
namespace functionObjects
{
    defineTypeNameAndDebug(cfdsWallCondensation, 0);
    addToRunTimeSelectionTable
    (
        functionObject,
        cfdsWallCondensation,
        dictionary
    );
}
}


// * * * * * * * * * * * * * * * * Constructors  * * * * * * * * * * * * * * //

Foam::functionObjects::cfdsWallCondensation::cfdsWallCondensation
(
    const word& name,
    const Time& runTime,
    const dictionary& dict
)
:
    fvMeshFunctionObject(name, runTime, dict),
    yIn_(0),
    MDry_(28.96),
    start_(0),
    ramp_(0),
    Le_(0.85),
    Sc_(0.6),
    Sct_(0.85),
    relaxMax_(0.2),
    radiation_(false)
{
    read(dict);

    cfds::createFields(mesh_);

    if (!mesh_.foundObject<volScalarField>("H2O"))
    {
        // Anfangs- und Randwerte aus dem Zeitordner (0/<region>/H2O)
        regIOobject::store
        (
            new volScalarField
            (
                IOobject
                (
                    "H2O",
                    mesh_.time().timeName(),
                    mesh_,
                    IOobject::MUST_READ,
                    IOobject::AUTO_WRITE
                ),
                mesh_
            )
        );
    }

    openFile();
}


// * * * * * * * * * * * * * Private Member Functions  * * * * * * * * * * * //

void Foam::functionObjects::cfdsWallCondensation::openFile()
{
    if (!Pstream::master())
    {
        return;
    }
    const fileName dir
    (
        mesh_.time().globalPath()/"postProcessing"/mesh_.name()/name()
       /mesh_.time().timeName()
    );
    mkDir(dir);
    file_.reset(new std::ofstream((dir/"balance.dat").c_str(), std::ios::app));
    *file_
        << "# Kondensation " << mesh_.name()
        << " (kg/s, W, m2, K, kg/m2/s; Rest = relativer Fehler, -1 = n. v.)\n"
        << "# Time ramp vapourIn vapourOut condensate massIn massOut"
        << " QsensWalls Qsuction Qlatent Qrad area relaxResidual"
        << " waterError massError energyError Hcond TwMin TwMax mdotMax\n";
    file_->precision(10);
}


// * * * * * * * * * * * * * * * Member Functions  * * * * * * * * * * * * * //

bool Foam::functionObjects::cfdsWallCondensation::read(const dictionary& dict)
{
    fvMeshFunctionObject::read(dict);

    dict.readEntry("patches", patchNames_);
    dict.readEntry("yIn", yIn_);
    dict.readEntry("MDry", MDry_);
    dict.readEntry("startIteration", start_);
    dict.readEntry("rampIterations", ramp_);
    Le_ = dict.getOrDefault<scalar>("Le", 0.85);
    Sc_ = dict.getOrDefault<scalar>("Sc", 0.6);
    Sct_ = dict.getOrDefault<scalar>("Sct", 0.85);
    relaxMax_ = dict.getOrDefault<scalar>("relaxMax", 0.2);
    radiation_ = dict.getOrDefault<bool>("radiation", false);

    const dictionary layers(dict.subOrEmptyDict("layerResistance"));
    patchIDs_.resize(patchNames_.size());
    resistance_.resize(patchNames_.size());
    forAll(patchNames_, i)
    {
        patchIDs_[i] = mesh_.boundaryMesh().findPatchID(patchNames_[i]);
        if (patchIDs_[i] < 0)
        {
            FatalIOErrorInFunction(dict)
                << "Patch " << patchNames_[i] << " fehlt im Gebiet "
                << mesh_.name() << exit(FatalIOError);
        }
        resistance_[i] = layers.getOrDefault<scalar>(patchNames_[i], 0);
    }
    return true;
}


bool Foam::functionObjects::cfdsWallCondensation::execute()
{
    const scalar t = mesh_.time().value();
    const scalar fR = ::cfds::rampFactor(t, start_, ramp_);

    const auto& phi = mesh_.lookupObject<surfaceScalarField>("phi");
    const auto& rho = mesh_.lookupObject<volScalarField>("rho");
    auto& U = mesh_.lookupObjectRef<volVectorField>("U");
    const auto& thermo =
        mesh_.lookupObject<fluidThermo>(basicThermo::dictName);
    const auto& turb = mesh_.lookupObject<compressible::turbulenceModel>
    (
        turbulenceModel::propertiesName
    );
    const volScalarField& he = thermo.he();
    const volScalarField& T = thermo.T();
    const volScalarField& p = thermo.p();

    auto& Y = mesh_.lookupObjectRef<volScalarField>("H2O");
    auto& Q = mesh_.lookupObjectRef<volScalarField>("cfdsQ");
    auto& QNbr = mesh_.lookupObjectRef<volScalarField>("cfdsQNbr");
    auto& Mdot = mesh_.lookupObjectRef<volScalarField>("cfdsMdot");
    auto& Sh = mesh_.lookupObjectRef<volScalarField>("cfdsSh");

    const volScalarField* qrPtr =
        radiation_ ? mesh_.findObject<volScalarField>("qr") : nullptr;

    const scalarField& V = mesh_.V();

    boolList isCondensing(mesh_.boundary().size(), false);
    for (const label patchi : patchIDs_)
    {
        isCondensing[patchi] = true;
    }

    // 1) Enthalpiebilanz des gerade gerechneten Zustands (vor jeder Änderung)
    scalar Ebnd = 0;
    forAll(mesh_.boundary(), patchi)
    {
        const fvPatch& patch = mesh_.boundary()[patchi];
        if (patch.coupled() || polyPatch::constraintType(patch.patch().type()))
        {
            continue;
        }
        const scalarField alpha(turb.alphaEff(patchi));
        Ebnd += sum
        (
            phi.boundaryField()[patchi]*he.boundaryField()[patchi]
          - alpha*he.boundaryField()[patchi].snGrad()*patch.magSf()
        );
    }
    reduce(Ebnd, sumOp<scalar>());
    const scalar intSh = gSum(Sh.primitiveField()*V);

    // 2) H2O auf dem Massenfluss des Lösers
    const volScalarField Gamma
    (
        "cfdsGamma",
        thermo.mu()/Sc_ + turb.mut()/Sct_
    );

    volScalarField::Internal sp
    (
        IOobject("cfdsSp", mesh_.time().timeName(), mesh_),
        mesh_,
        dimensionedScalar(dimMass/dimVolume/dimTime, Zero)
    );
    volScalarField::Internal su("cfdsSu", sp);

    forAll(patchIDs_, i)
    {
        const label patchi = patchIDs_[i];
        const fvPatch& patch = mesh_.boundary()[patchi];
        const labelUList& cells = patch.faceCells();
        const scalarField alpha(turb.alphaEff(patchi));
        const scalarField& delta = patch.deltaCoeffs();
        const scalarField& area = patch.magSf();
        const scalarField& Tw = T.boundaryField()[patchi];
        const scalarField& pw = p.boundaryField()[patchi];

        forAll(cells, f)
        {
            const label c = cells[f];
            const scalar G =
                fR*alpha[f]*delta[f]*::pow(Le_, -2.0/3.0)*area[f];
            const scalar Yw =
                ::cfds::saturationMassFraction(Tw[f], pw[f], MDry_);
            double S = 0;
            double Sp = 0;
            ::cfds::sinkTerms(G, Yw, Y[c], S, Sp);
            sp[c] += Sp/V[c];
            su[c] += (Sp*Y[c] - S)/V[c];
        }
    }

    {
        fvScalarMatrix YEqn
        (
            fvm::div(phi, Y, "div(phi,H2O)")
          - fvm::laplacian(Gamma, Y, "laplacian(Gamma,H2O)")
          + fvm::Sp(sp, Y)
         ==
            su
        );
        YEqn.relax();
        YEqn.solve();
    }
    Y.primitiveFieldRef() = max(min(Y.primitiveField(), 1.0), 0.0);
    Y.correctBoundaryConditions();

    // 3) Kondensatstrom, Wandabsaugung und Wärmequellen
    Sh.primitiveFieldRef() = 0;

    scalar sumStar = 0;
    scalar sumDiff = 0;
    scalar Qsuc = 0;
    scalar Qlat = 0;
    scalar Qsens = 0;
    scalar Qrad = 0;
    scalar condensate = 0;
    scalar Hcond = 0;
    scalar area = 0;
    scalar TwMin = GREAT;
    scalar TwMax = -GREAT;
    scalar mdotMax = 0;

    forAll(patchIDs_, i)
    {
        const label patchi = patchIDs_[i];
        const fvPatch& patch = mesh_.boundary()[patchi];
        const labelUList& cells = patch.faceCells();
        const scalarField& magSf = patch.magSf();
        const scalarField& delta = patch.deltaCoeffs();
        const vectorField n(patch.nf());
        const scalarField alpha(turb.alphaEff(patchi));
        const scalarField& Tw = T.boundaryField()[patchi];
        const scalarField& pw = p.boundaryField()[patchi];
        const scalarField& rhow = rho.boundaryField()[patchi];
        const scalarField& hw = he.boundaryField()[patchi];
        const scalarField hSnGrad(he.boundaryField()[patchi].snGrad());
        const scalarField& phiw = phi.boundaryField()[patchi];

        // dynamic_cast: temperatureCoupledBase hat keinen typeName (kein refCast)
        const auto* Tbc = dynamic_cast<const temperatureCoupledBase*>
        (
            &T.boundaryField()[patchi]
        );
        if (!Tbc)
        {
            FatalErrorInFunction
                << "T an " << patch.name()
                << " ist keine gekoppelte Temperaturrandbedingung"
                << exit(FatalError);
        }
        // derselbe Ausdruck wie in turbulentTemperatureRadCoupledMixed
        const scalarField K(Tbc->kappa(Tw)*delta);

        const scalarField mOld(Mdot.boundaryField()[patchi]);
        scalarField mNew(mOld.size(), Zero);
        scalarField qWall(mOld.size(), Zero);
        scalarField qSolid(mOld.size(), Zero);
        vectorField Uw(U.boundaryField()[patchi]);

        forAll(cells, f)
        {
            const label c = cells[f];
            const scalar g = alpha[f]*delta[f]*::pow(Le_, -2.0/3.0);
            const scalar Yw =
                ::cfds::saturationMassFraction(Tw[f], pw[f], MDry_);
            const scalar mStar = fR*g*::cfds::drivingForce(Yw, Y[c]);

            if (fR > 0)
            {
                const scalar hLat =
                    g*::cfds::latentHeat(Tw[f])
                   *::cfds::saturationSlope(Tw[f], pw[f], MDry_);
                const scalar lambda =
                    ::cfds::relaxationFactor(hLat, K[f], relaxMax_);
                mNew[f] = max((1 - lambda)*mOld[f] + lambda*mStar, scalar(0));
            }

            const scalar r = ::cfds::latentHeat(Tw[f]);
            const scalar dh = he[c] - hw[f];
            qWall[f] = mNew[f]*(r + dh);
            if (qrPtr)
            {
                const scalar qr = qrPtr->boundaryField()[patchi][f];
                qWall[f] += qr;
                Qrad += qr*magSf[f];
            }
            qSolid[f] =
                ::cfds::solidSideFlux(qWall[f], K[f], resistance_[i]);
            Sh[c] -= mNew[f]*magSf[f]*dh/V[c];

            Uw[f] += n[f]*(mNew[f]/rhow[f] - (n[f] & Uw[f]));

            // Bilanzgrößen aus dem Fluss, den der Löser gerade verwendet hat
            sumStar += mStar*magSf[f];
            sumDiff += mag(mStar - mOld[f])*magSf[f];
            condensate += phiw[f];
            Qlat += phiw[f]*r;
            Qsuc += phiw[f]*dh;
            Qsens -= alpha[f]*hSnGrad[f]*magSf[f];
            Hcond += phiw[f]*4186.0*(Tw[f] - 273.15);
            if (phiw[f] > 1e-7*magSf[f])
            {
                area += magSf[f];
            }
            TwMin = min(TwMin, Tw[f]);
            TwMax = max(TwMax, Tw[f]);
            mdotMax = max(mdotMax, mNew[f]);
        }

        Mdot.boundaryFieldRef()[patchi] == mNew;
        Q.boundaryFieldRef()[patchi] == qWall;
        QNbr.boundaryFieldRef()[patchi] == qSolid;
        U.boundaryFieldRef()[patchi] == Uw;
    }

    // 4) Bilanz über alle übrigen Ränder
    scalar vIn = 0;
    scalar vOut = 0;
    scalar mIn = 0;
    scalar mOut = 0;
    scalar Qwalls = 0;          // fühlbare Wärme an nicht kondensierende Wände

    forAll(mesh_.boundary(), patchi)
    {
        const fvPatch& patch = mesh_.boundary()[patchi];
        if (patch.coupled() || polyPatch::constraintType(patch.patch().type()))
        {
            continue;
        }
        if (isCondensing[patchi])
        {
            continue;
        }
        const scalarField& phib = phi.boundaryField()[patchi];
        const scalarField& Yb = Y.boundaryField()[patchi];
        const scalarField grad(Y.boundaryField()[patchi].snGrad());
        const scalarField& Gb = Gamma.boundaryField()[patchi];
        const scalarField& magSf = patch.magSf();

        forAll(phib, f)
        {
            const scalar flux = phib[f]*Yb[f] - Gb[f]*grad[f]*magSf[f];
            if (phib[f] < 0)
            {
                vIn -= flux;
                mIn -= phib[f];
            }
            else
            {
                vOut += flux;
                mOut += phib[f];
            }
        }

        if (isA<wallPolyPatch>(patch.patch()))
        {
            const scalarField alpha(turb.alphaEff(patchi));
            const scalarField hSnGrad(he.boundaryField()[patchi].snGrad());
            Qwalls -= sum(alpha*hSnGrad*magSf);
            if (qrPtr)
            {
                Qrad += sum(qrPtr->boundaryField()[patchi]*magSf);
            }
        }
    }

    reduce(vIn, sumOp<scalar>());
    reduce(vOut, sumOp<scalar>());
    reduce(mIn, sumOp<scalar>());
    reduce(mOut, sumOp<scalar>());
    reduce(Qwalls, sumOp<scalar>());
    reduce(Qrad, sumOp<scalar>());
    reduce(Qsens, sumOp<scalar>());
    reduce(Qsuc, sumOp<scalar>());
    reduce(Qlat, sumOp<scalar>());
    reduce(condensate, sumOp<scalar>());
    reduce(Hcond, sumOp<scalar>());
    reduce(area, sumOp<scalar>());
    reduce(sumStar, sumOp<scalar>());
    reduce(sumDiff, sumOp<scalar>());
    reduce(TwMin, minOp<scalar>());
    reduce(TwMax, maxOp<scalar>());
    reduce(mdotMax, maxOp<scalar>());
    Qsens += Qwalls;

    // Nahezu trockene Wand: Fehler gegen 1 % des Dampfzustroms bzw. absolut
    const scalar relaxResidual =
        sumStar > 1e-4*max(vIn, SMALL) ? sumDiff/sumStar
      : sumDiff/max(1e-2*vIn, SMALL);
    const scalar waterError =
        (vIn - vOut - condensate)
       /max(max(mag(condensate), 1e-2*vIn), SMALL);
    const scalar massError = (mIn - mOut - condensate)/max(mIn, SMALL);
    const scalar energyError =
        radiation_ ? scalar(-1)
      : mag(Ebnd - intSh)/max(mag(Qsens + Qsuc + Qlat), 1.0);

    Info<< type() << " " << name() << ": Kondensat " << condensate
        << " kg/s, latent " << Qlat << " W, |m*-m''| " << relaxResidual
        << ", Wasserbilanz " << waterError << endl;

    if (file_)
    {
        *file_
            << t << ' ' << fR << ' ' << vIn << ' ' << vOut << ' '
            << condensate << ' ' << mIn << ' ' << mOut << ' '
            << Qsens << ' ' << Qsuc << ' ' << Qlat << ' ' << Qrad << ' '
            << area << ' ' << relaxResidual << ' ' << waterError << ' '
            << massError << ' ' << energyError << ' ' << Hcond << ' '
            << TwMin << ' ' << TwMax << ' ' << mdotMax << std::endl;
    }

    return true;
}


bool Foam::functionObjects::cfdsWallCondensation::write()
{
    return true;
}
