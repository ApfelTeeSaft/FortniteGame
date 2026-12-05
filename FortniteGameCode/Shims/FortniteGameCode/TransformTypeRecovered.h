// FTransform's definition (Core's Math/TransformVectorized.h), without the bodies that read the
// unit's GlobalVectorConstants: TransformRecovered.h defines those (the default constructor) after
// a unit's constants. A class definition emits no code, so this is declared in every unit
// (UHTRecovered.h) for the members of that type; only units with the constants construct one.
// Not recovered code.
#pragma once

#include "FortniteGameCode/VectorRecovered.h"
#include "FortniteGameCode/AxisRecovered.h"

struct FQuat;   // MathDecls.h; the unity units include this header before it
struct FVector;
struct FMatrix;
struct FRotator;
class ScalarRegister;   // QuatRecovered.h

// Math/TransformVectorized.h. noexport: no StaticStruct. DiagnosticCheckNaN_All() is empty in
// shipping (ENABLE_NAN_DIAGNOSTIC 0).
__declspec(align(16)) struct FTransform
{
protected:
	VectorRegister	Rotation;
	VectorRegister	Translation;
	VectorRegister Scale3D;
public:
	__forceinline FTransform();   // TransformRecovered.h, after the unit's constants

	__forceinline FTransform(const FTransform& InTransform) :
		Rotation(InTransform.Rotation),
		Translation(InTransform.Translation),
		Scale3D(InTransform.Scale3D)
	{
	}

	__forceinline FTransform& operator=(const FTransform& Other)
	{
		this->Rotation = Other.Rotation;
		this->Translation = Other.Translation;
		this->Scale3D = Other.Scale3D;

		return *this;
	}

	// QuatRecovered.h
	FQuat GetRotation() const;
	FQuat TransformRotation(const FQuat& Q) const;
	FQuat InverseTransformRotation(const FQuat& Q) const;
	void ToMatrixInternal( VectorRegister& OutDiagonals, VectorRegister& OutAdds, VectorRegister& OutSubtracts ) const;
	FMatrix ToMatrixWithScale() const;
	FVector InverseTransformPosition(const FVector &V) const;
	// The default Tolerance (ScalarRegister(GlobalVectorConstants::SmallNumber)) is given with the
	// definition, after the unit's constants.
	static VectorRegister GetSafeScaleReciprocal(const VectorRegister& InScale, const ScalarRegister& Tolerance);
	FTransform(const FQuat& InRotation, const FVector& InTranslation, const FVector& InScale3D);
	void NormalizeRotation();
	void Blend(const FTransform& Atom1, const FTransform& Atom2, float Alpha);
	FRotator Rotator() const;
	void SetRotation(const FQuat& NewRotation);
	void SetTranslation(const FVector& NewTranslation);
	void SetScale3D(const FVector& NewScale3D);
	FVector GetTranslation() const;
	FVector GetScale3D() const;
#if FNGC_CORE_MATH_EXTRAS   // MathDecls.h
	static const FTransform Identity;   // CORE_API, Math/TransformVectorized.cpp
	FTransform GetRelativeTransform(const FTransform& Other) const;
	FTransform GetRelativeTransformReverse(const FTransform& Other) const;
	void SetToRelativeTransform(const FTransform& ParentTransform);
	static void GetRelativeTransformUsingMatrixWithScale(FTransform* OutTransform, const FTransform* Base, const FTransform* Relative);
	static void ConstructTransformFromMatrixWithDesiredScale(const FMatrix& AMatrix, const FMatrix& BMatrix, const VectorRegister& DesiredScale, FTransform& OutTransform);
	bool IsRotationNormalized() const;
	// TransformMathRecovered.h
	FTransform(const VectorRegister& InRotation, const VectorRegister& InTranslation, const VectorRegister& InScale3D);
	FTransform Inverse() const;
	FTransform InverseFast() const;
	static void MultiplyUsingMatrixWithScale(FTransform* OutTransform, const FTransform* A, const FTransform* B);
	static void Multiply(FTransform* OutTransform, const FTransform* A, const FTransform* B);
	FTransform operator*(const FTransform& Other) const;
private:
	static bool Private_AnyHasNegativeScale(const VectorRegister& InScale3D, const  VectorRegister& InOtherScale3D);
public:
#endif
	FVector TransformVectorNoScale(const FVector& V) const;
	FVector GetUnitAxis( EAxis::Type InAxis ) const;
};
