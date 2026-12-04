// UE4.20 Core's named format arguments: Internationalization/Text.h
// (EFormatArgumentType, FFormatArgumentValue, FFormatNamedArguments) and LocKeyFuncs.h
// (FLocKeyMapFuncs, only named). Member layout, the float constructor and destruction follow
// the 4.20 source. Not recovered code.
#pragma once

#include "FortniteGameCode/TextRecovered.h"
#include "FortniteGameCode/SetRecovered.h"
#include "FortniteGameCode/OptionalRecovered.h"

// Internationalization/Text.h
namespace EFormatArgumentType
{
	enum Type
	{
		Int,
		UInt,
		Float,
		Double,
		Text,
		Gender,
		// Add new enum types at the end only! They are serialized by index.
	};
}

class FFormatArgumentValue
{
public:
	FFormatArgumentValue(const float Value)
		: Type(EFormatArgumentType::Float)
	{
		FloatValue = Value;
	}

private:
	EFormatArgumentType::Type Type;
	union
	{
		int64 IntValue;
		uint64 UIntValue;
		float FloatValue;
		double DoubleValue;
	};
	TOptional<FText> TextValue;
};

// Internationalization/LocKeyFuncs.h: case sensitive hashing for the map's FString keys.
template <typename ValueType>
struct FLocKeyMapFuncs;

typedef TMap<FString, FFormatArgumentValue, FDefaultSetAllocator, FLocKeyMapFuncs<FFormatArgumentValue>> FFormatNamedArguments;
