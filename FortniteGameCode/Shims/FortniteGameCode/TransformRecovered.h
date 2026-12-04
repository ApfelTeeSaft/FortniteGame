// FTransform and the vector helpers its constructors use, from the UE4.20 headers: Core's
// Math/UnrealMathSSE.h and TransformVectorized.h. Not recovered code.
//
// Its default constructor reads GlobalVectorConstants::FloatOne and XYZMask, which each unity
// unit defines itself (VectorRecovered.h). tools/codegen/unity.py includes this after a unit's
// constants, in the units that have both.
#pragma once

#include "FortniteGameCode/TransformTypeRecovered.h"   // the class definition

#define VectorZero()					_mm_setzero_ps()
#define VectorOne()						(GlobalVectorConstants::FloatOne)
#define VectorSet_W0( Vec )		_mm_and_ps( Vec, GlobalVectorConstants::XYZMask )

__forceinline VectorRegister VectorSet_W1( const VectorRegister& Vector )
{
	// Temp = (Vector[2]. Vector[3], 1.0f, 1.0f)
	VectorRegister Temp = _mm_movehl_ps( VectorOne(), Vector );

	// Return (Vector[0], Vector[1], Vector[2], 1.0f)
	return _mm_shuffle_ps( Vector, Temp, SHUFFLEMASK(0,1,0,3) );
}

// Math/TransformVectorized.h: the default constructor, which reads FloatOne and XYZMask.
__forceinline FTransform::FTransform()
{
	// Rotation = {0,0,0,1)
	Rotation = VectorSet_W1( VectorZero() );
	// Translation = {0,0,0,0)
	Translation = VectorZero();
	// Scale3D = {1,1,1,0);
	Scale3D = VectorSet_W0( VectorOne() );
}
