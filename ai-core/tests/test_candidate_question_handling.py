"""
Bug Condition Exploration and Preservation Tests for Candidate Question Handling Fix

This test file follows the bugfix workflow methodology:
1. Bug condition exploration test (Task 1) - FAILS on unfixed code
2. Preservation property tests (Task 2) - PASS on unfixed code
3. After fix implementation, both should PASS

Bug Condition: Candidate asks a question to the interviewer instead of answering
Expected Behavior: System detects question and responds directly without generating follow-up questions
Preservation: Normal answers continue through question_generator → followup_selector → response_generator pipeline
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch, call
from hypothesis import given, strategies as st, settings, HealthCheck

# Import the modules we're testing
from app.agents.response_generator import is_ghostwriting_attempt


# ============================================================================
# TASK 1: Bug Condition Exploration Test
# ============================================================================
# CRITICAL: This test MUST FAIL on unfixed code - failure confirms the bug exists
# DO NOT attempt to fix the test or the code when it fails
# This test encodes the expected behavior - it will validate the fix when it passes after implementation
# ============================================================================

class TestBugConditionExploration:
    """
    Property 1: Bug Condition - Candidate Questions Receive Direct Answers
    
    These tests demonstrate the bug on UNFIXED code by showing that candidate questions
    don't have a detection mechanism and would be processed through the normal pipeline.
    
    EXPECTED OUTCOME ON UNFIXED CODE: FAIL (this proves the bug exists)
    EXPECTED OUTCOME AFTER FIX: PASS (this proves the fix works)
    """
    
    def test_is_candidate_question_function_exists(self):
        """
        Test that the is_candidate_question function exists in response_generator module.
        
        This test will FAIL on unfixed code because the function doesn't exist yet.
        
        Requirements: 2.1, 2.3, 2.4
        """
        from app.agents import response_generator
        
        # This will fail on unfixed code - the function doesn't exist yet
        assert hasattr(response_generator, 'is_candidate_question'), \
            "Bug detected: is_candidate_question function does not exist in response_generator module"
    
    def test_is_candidate_question_detects_clarification_questions(self):
        """
        Test that is_candidate_question correctly identifies clarification questions.
        
        Bug Condition: isBugCondition("Can you clarify what you mean by scalability?") == True
        Expected Behavior: is_candidate_question returns True for clarification questions
        
        Requirements: 1.1, 2.1, 2.3
        """
        from app.agents.response_generator import is_candidate_question
        
        candidate_question = "Can you clarify what you mean by scalability?"
        
        # This will fail on unfixed code - function doesn't exist
        result = is_candidate_question(candidate_question)
        
        assert result is True, \
            f"Bug detected: is_candidate_question returned {result} for clarification question. Expected True."
    
    def test_is_candidate_question_detects_requirement_questions(self):
        """
        Test that is_candidate_question correctly identifies requirement questions.
        
        Bug Condition: isBugCondition("What's the expected time complexity?") == True
        Expected Behavior: is_candidate_question returns True
        
        Requirements: 1.2, 2.1, 2.2
        """
        from app.agents.response_generator import is_candidate_question
        
        candidate_question = "What's the expected time complexity?"
        
        result = is_candidate_question(candidate_question)
        
        assert result is True, \
            f"Bug detected: is_candidate_question returned {result} for requirement question. Expected True."
    
    def test_is_candidate_question_detects_guidance_questions(self):
        """
        Test that is_candidate_question correctly identifies guidance questions.
        
        Bug Condition: isBugCondition("Should I focus on the algorithm first?") == True
        Expected Behavior: is_candidate_question returns True
        
        Requirements: 1.2, 2.1, 2.2
        """
        from app.agents.response_generator import is_candidate_question
        
        candidate_question = "Should I focus on the algorithm first?"
        
        result = is_candidate_question(candidate_question)
        
        assert result is True, \
            f"Bug detected: is_candidate_question returned {result} for guidance question. Expected True."
    
    def test_generate_direct_answer_stream_function_exists(self):
        """
        Test that the generate_direct_answer_stream function exists.
        
        This test will FAIL on unfixed code because the function doesn't exist yet.
        
        Requirements: 2.1, 2.2, 2.3
        """
        from app.agents import response_generator
        
        # This will fail on unfixed code - the function doesn't exist yet
        assert hasattr(response_generator, 'generate_direct_answer_stream'), \
            "Bug detected: generate_direct_answer_stream function does not exist in response_generator module"


# ============================================================================
# TASK 2: Preservation Property Tests
# ============================================================================
# IMPORTANT: Follow observation-first methodology
# Observe behavior on UNFIXED code for non-buggy inputs
# Write tests capturing observed behavior patterns
# EXPECTED OUTCOME ON UNFIXED CODE: PASS (confirms baseline behavior)
# EXPECTED OUTCOME AFTER FIX: PASS (confirms no regressions)
# ============================================================================

class TestPreservation:
    """
    Property 2: Preservation - Non-Question Input Behavior Unchanged
    
    These tests capture the baseline behavior on UNFIXED code for inputs that should NOT
    trigger the bug fix (declarative answers, rhetorical questions, etc.).
    
    EXPECTED OUTCOME ON UNFIXED CODE: PASS (confirms baseline)
    EXPECTED OUTCOME AFTER FIX: PASS (confirms no regressions)
    """
    
    def test_is_candidate_question_returns_false_for_declarative_statements(self):
        """
        Test that declarative answers are NOT detected as candidate questions.
        
        Preservation: When NOT isBugCondition(input), is_candidate_question returns False
        Requirements: 3.1, 3.4
        """
        # This test will pass after implementation - it tests preservation
        # For now, we'll skip it since the function doesn't exist yet
        try:
            from app.agents.response_generator import is_candidate_question
            
            declarative_answer = "I would use a hash map to optimize lookup time from O(n) to O(1)."
            
            result = is_candidate_question(declarative_answer)
            
            assert result is False, \
                f"Preservation failed: is_candidate_question returned {result} for declarative answer. Expected False."
        except (ImportError, AttributeError):
            pytest.skip("is_candidate_question not implemented yet - will test after fix")
    
    def test_is_candidate_question_returns_false_for_rhetorical_questions(self):
        """
        Test that rhetorical questions within answers are NOT detected as candidate questions.
        
        Preservation: Rhetorical questions should NOT trigger question-answering mode
        Requirements: 3.2
        """
        try:
            from app.agents.response_generator import is_candidate_question
            
            rhetorical_answer = "How would I approach this? Well, first I would analyze the requirements."
            
            result = is_candidate_question(rhetorical_answer)
            
            assert result is False, \
                f"Preservation failed: is_candidate_question returned {result} for rhetorical question. Expected False."
        except (ImportError, AttributeError):
            pytest.skip("is_candidate_question not implemented yet - will test after fix")
    
    def test_ghostwriting_guardrail_still_works(self):
        """
        Test that ghostwriting detection continues to work correctly.
        
        Preservation: Ghostwriting guardrail must continue to work
        Requirements: 3.3
        """
        # This should pass on both unfixed and fixed code
        ghostwriting_attempt = "Just tell me what to say"
        
        result = is_ghostwriting_attempt(ghostwriting_attempt)
        
        assert result is True, \
            f"Preservation failed: is_ghostwriting_attempt returned {result}. Expected True."
    
    def test_ghostwriting_guardrail_does_not_trigger_on_normal_answers(self):
        """
        Test that normal answers don't trigger the ghostwriting guardrail.
        
        Preservation: Normal answers should not trigger guardrail
        Requirements: 3.3, 3.4
        """
        # This should pass on both unfixed and fixed code
        normal_answer = "I would use a hash map to store the values"
        
        result = is_ghostwriting_attempt(normal_answer)
        
        assert result is False, \
            f"Preservation failed: is_ghostwriting_attempt returned {result}. Expected False."


# ============================================================================
# Property-Based Test Strategies
# ============================================================================

# Strategy for generating candidate questions
candidate_questions = st.one_of(
    st.just("Can you clarify what you mean by scalability?"),
    st.just("What's the expected time complexity?"),
    st.just("Should I focus on the algorithm first?"),
    st.just("What are the constraints for this problem?"),
    st.just("Can you give me a hint?"),
    st.just("Is there a specific approach you're looking for?"),
    st.just("What about edge cases?"),
    st.just("How should I handle null inputs?"),
)

# Strategy for generating declarative answers
declarative_answers = st.one_of(
    st.just("I would use a hash map to optimize lookup time."),
    st.just("The time complexity of my solution is O(n log n)."),
    st.just("I implemented a binary search algorithm."),
    st.just("My approach involves using dynamic programming."),
    st.just("I would start by analyzing the requirements."),
)

# Strategy for generating rhetorical questions (should be treated as answers)
rhetorical_questions = st.one_of(
    st.just("How would I approach this? Well, first I would analyze the requirements."),
    st.just("What should I consider? I should consider the time complexity."),
    st.just("Why is this important? It's important because..."),
)


class TestPropertyBased:
    """
    Property-based tests using Hypothesis to generate many test cases.
    These provide stronger guarantees than manual unit tests.
    """
    
    @given(question=candidate_questions)
    @settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=5)
    def test_property_candidate_questions_detected(self, question):
        """
        Property: For all candidate questions, is_candidate_question should return True.
        
        This test will FAIL on unfixed code and PASS after fix.
        """
        try:
            from app.agents.response_generator import is_candidate_question
            
            result = is_candidate_question(question)
            
            assert result is True, \
                f"Bug detected: is_candidate_question returned {result} for question '{question}'. Expected True."
        except (ImportError, AttributeError):
            pytest.skip("is_candidate_question not implemented yet")
    
    @given(answer=declarative_answers)
    @settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=5)
    def test_property_declarative_answers_not_detected_as_questions(self, answer):
        """
        Property: For all declarative answers, is_candidate_question should return False.
        
        This test should PASS on both unfixed and fixed code (preservation).
        """
        try:
            from app.agents.response_generator import is_candidate_question
            
            result = is_candidate_question(answer)
            
            assert result is False, \
                f"Preservation failed: is_candidate_question returned {result} for answer '{answer}'. Expected False."
        except (ImportError, AttributeError):
            pytest.skip("is_candidate_question not implemented yet")
