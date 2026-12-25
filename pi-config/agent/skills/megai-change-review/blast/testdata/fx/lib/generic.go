package lib

// Twice is generic: calls reach its instances, not the origin.
func Twice[T any](v T) []T { return []T{v, v} }

// Box is a generic type with a method.
type Box[T any] struct{ V T }

// Get returns the boxed value.
func (b Box[T]) Get() T { return b.V }
