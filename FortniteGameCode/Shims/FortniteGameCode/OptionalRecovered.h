// UE4.20 Core's Misc/Optional.h: TOptional's member layout, construction and destruction
// follow the 4.20 source. Not recovered code.
//
// Included by every unit (EngineStructsRecovered.h): FARFilter's TagsAndValues in
// Classes.gen.h, and FFormatArgumentValue (FormatArgumentsRecovered.h).
#pragma once

#include "FortniteGameCode/ContainersRecovered.h"

// Misc/Optional.h: construction and destruction.
template<typename OptionalType>
struct TOptional
{
public:
	/** Construct an OptionaType with no value; i.e. unset */
	TOptional()
		: bIsSet(false)
	{
	}

	~TOptional()
	{
		Reset();
	}

	void Reset()
	{
		if (bIsSet)
		{
			bIsSet = false;

			// We need a typedef here because VC won't compile the destructor call below if OptionalType itself has a member called OptionalType
			typedef OptionalType OptionalDestructOptionalType;
			((OptionalType*)&Value)->OptionalDestructOptionalType::~OptionalDestructOptionalType();
		}
	}

private:
	TTypeCompatibleBytes<OptionalType> Value;
	bool bIsSet;
};
