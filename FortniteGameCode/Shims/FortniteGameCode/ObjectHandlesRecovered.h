// UE4.20 object handles reflected members use: UObject/SoftObjectPtr.h (TSoftClassPtr),
// UObject/ScriptInterface.h (FScriptInterface, TScriptInterface) and UObject/LazyObjectPtr.h
// (FUniqueObjectGuid, FLazyObjectPtr, TLazyObjectPtr). Members and layout as in 4.20; the
// operations are omitted because no recovered code calls them. Not recovered code.
#pragma once

#include "FortniteGameCode/ScriptRecovered.h"   // FGuid, FWeakObjectPtr, TPersistentObjectPtr, FSoftObjectPtr

template<class TClass = UObject>
class TSoftClassPtr
{
	template <class TClassA>
	friend class TSoftClassPtr;

public:
	/** Default constructor, will be null */
	__forceinline TSoftClassPtr()
	{
	}

private:
	FSoftObjectPtr SoftObjectPtr;
};

class FScriptInterface
{
private:
	/** A pointer to a UObject that implements a native interface. */
	UObject* ObjectPointer;

	/** Pointer to the location of the interface object within the UObject referenced by ObjectPointer. */
	void* InterfacePointer;
};

template<class InterfaceType>
class TScriptInterface : public FScriptInterface
{
};

struct FUniqueObjectGuid
{
private:
	/** Guid representing the object, should be unique */
	FGuid Guid;
};

struct FLazyObjectPtr : public TPersistentObjectPtr<FUniqueObjectGuid>
{
};

template<class T = UObject>
struct TLazyObjectPtr : private FLazyObjectPtr
{
};
