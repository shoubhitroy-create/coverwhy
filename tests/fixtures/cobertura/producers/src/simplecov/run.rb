require "simplecov"
require "simplecov-cobertura"
SimpleCov.formatter = SimpleCov::Formatter::CoberturaFormatter
SimpleCov.start { enable_coverage :branch }
require_relative "lib/calc"
require_relative "lib/util"
c = Calc.new
c.add(1, 2)
c.sign(-1)
twice(3)
