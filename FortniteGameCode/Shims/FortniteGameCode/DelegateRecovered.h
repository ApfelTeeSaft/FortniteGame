// UE4.20 dynamic delegates: UObject/ScriptDelegates.h (TScriptDelegate, TMulticastScriptDelegate)
// and Delegates/DelegateSignatureImpl.inl (TBaseDynamicDelegate, TBaseDynamicMulticastDelegate),
// the bases DECLARE_DYNAMIC_[MULTICAST_]DELEGATE_* types derive from. Members and layout as in
// 4.20 (0x10 bytes each); binding, execution and broadcasting are omitted because no recovered
// code calls them. Classes.gen.h declares the delegate types the reflected members use.
// Not recovered code.
#pragma once

#include "FortniteGameCode/ContainersRecovered.h"        // TArray
#include "FortniteGameCode/EngineStructsRecovered.h"     // FWeakObjectPtr, FName

template <typename TWeakPtr = FWeakObjectPtr>
class TScriptDelegate
{
protected:
	/** The object bound to this delegate, or nullptr if no object is bound */
	TWeakPtr Object;

	/** Name of the function to call on the bound object */
	FName FunctionName;
};

template <typename TWeakPtr = FWeakObjectPtr>
class TMulticastScriptDelegate
{
protected:
	/** Ordered list functions to invoke when the Broadcast function is called */
	typedef TArray< TScriptDelegate<TWeakPtr> > FInvocationList;
	mutable FInvocationList InvocationList;
};

typedef TScriptDelegate<> FScriptDelegate;
typedef TMulticastScriptDelegate<> FMulticastScriptDelegate;

template <typename TWeakPtr, typename RetValType, typename... ParamTypes>
class TBaseDynamicDelegate : public TScriptDelegate<TWeakPtr>
{
};

template <typename TWeakPtr, typename RetValType, typename... ParamTypes>
class TBaseDynamicMulticastDelegate : public TMulticastScriptDelegate<TWeakPtr>
{
};
